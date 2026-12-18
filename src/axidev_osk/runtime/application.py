"""Application runtime: run the profiles of the first usable root config on the engine.

The runtime owns process lifecycle, services, windows, and the queue. Every
decision about what appears and how controls behave comes from the running
profile, which ``profile.switch`` replaces with another profile of the same
root config.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import cast

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ..application.linux_permissions import open_permission_setup_terminal
from ..application.quit_controller import ApplicationQuitController
from ..attachments.runtime import AttachmentRuntime
from ..config.profile import ProfileConfig, RootConfig
from ..config.reader import ConfigError
from ..config_files import ConfigSource, choose_config
from ..hot_corner.service import HotCornerService
from ..messages import MessageResult, RuntimeEvent
from ..services import register_services
from ..services.keyboard import KeyboardService
from ..services.process import ProcessService
from ..services.saved_state import SavedStateService
from ..services.stdio import StdioService
from ..styles.theme import AppTheme, installed_styles
from ..windows.builder import RuntimeWindow, build_profile_window
from .app_messages import (
    QuitReason,
    APP_ACTION_DECODERS,
    APP_QUIT,
    APP_QUIT_REQUESTED,
    LINUX_OPEN_PERMISSION_SETUP,
    PROFILE_START,
    PROFILE_SWITCH,
    SECURE_INPUT_PANEL_PREPARE,
    SECURE_INPUT_PANEL_RELEASE,
    WINDOW_CLOSE_REQUESTED,
    AppQuitArguments,
    ProfileSwitchArguments,
    WindowCloseRequestedArguments,
    app_quit,
    app_quit_requested,
    config_failed,
    linux_permission_setup_opened,
    profile_start,
    secure_input_panel_prepare,
    secure_input_panel_prepared,
    secure_input_panel_release,
    secure_input_panel_released,
    window_close,
)
from .decoding import EmptyArguments
from .dispatcher import Dispatcher, Unsubscribe
from .engine import build_engine
from .engine_messages import running_profile, system_theme_changed
from .event_handlers import PointerDragRouter, RelativePointer, register_display_recovery, register_window_actions
from .qt_wake import QtDispatcherWake
from .registries import ServiceRegistry
from .window_manager import WindowFactory, WindowManager

_logger = logging.getLogger(__name__)


def _has_panel(profile: ProfileConfig) -> bool:
    return any(attachment.kind == "secure_input_panel" for attachment in profile.attachments)


class ApplicationRuntime:
    """Own QApplication-facing lifecycle, services, the queue, and the running profile's windows."""

    def __init__(
        self,
        app: QApplication,
        *,
        config_sources: Sequence[ConfigSource],
        services: ServiceRegistry | None = None,
        confirm_quit: bool = True,
        show_startup_windows: bool = True,
        saved_state: SavedStateService | None = None,
        needs_panel: bool = False,
        context: Sequence[str] = (),
    ) -> None:
        """Create the runtime for the first of ``config_sources`` that can be used.

        Args:
            app: Existing QApplication.
            config_sources: Root configs to try in order; a profile hears ``config.failed`` for each that cannot be used.
            services: Optional pre-populated service registry for tests.
            confirm_quit: Whether quit requests may ask the profile before shutting down.
            show_startup_windows: Whether to show ``show_on_start`` windows immediately.
            saved_state: Where saved variables and the last profile are kept; ``None`` keeps nothing.
            needs_panel: Whether the app runs for the lock screen, which needs a profile with a
                ``secure_input_panel``; a config or a last profile without one is not used.
            context: What the launch says about where and how the app runs, for profiles to read.
        """

        self._app = app
        self._context = list(context)
        self._theme = AppTheme(app)
        self._theme.changed.connect(self._report_system_theme)
        self._show_startup_windows = show_startup_windows
        self._panel_prepared = False
        self._dispatcher = Dispatcher()
        self._dispatcher_wake = QtDispatcherWake(self._dispatcher, parent=app)
        self._services = services or ServiceRegistry()
        if services is None:
            register_services(self._services, parent=app)
        self._keyboard = self._services.get("keyboard", KeyboardService)
        processes = ProcessService(parent=app)
        self._services.register("processes", processes)
        self._saved_state = saved_state
        if saved_state is not None:
            self._services.register("saved_state", saved_state)
        self._stdio = StdioService()
        self._services.register("stdio", self._stdio)
        engine = build_engine(
            self._dispatcher, keyboard=self._keyboard, processes=processes, saved_state=saved_state, stdio=self._stdio
        )
        self.engine = engine
        hot_corners = self._services.find("hot_corner")
        self._attachments = AttachmentRuntime(
            engine.bindings,
            engine.attachments,
            window_lookup=lambda window_id: self._window_manager.get(window_id),
            hot_corners=hot_corners if isinstance(hot_corners, HotCornerService) else None,
        )

        def decode(data: object) -> RootConfig:
            root = engine.decoder().decode_config(data)
            if needs_panel and not _has_panel(root.active):
                raise ConfigError(
                    f"config.profiles.{root.active_profile}.attachments: the lock screen needs a secure_input_panel"
                )
            return root

        self._config = choose_config(config_sources, decode)
        self._root: RootConfig = self._config.root
        if self._root.stdio is not None and self._services.find("secure_input_panel_worker") is not None:
            _logger.warning("stdio stays off: the lock screen controls this app over standard input and output")
        else:
            self._stdio.message_format = self._root.stdio
        self._profile: ProfileConfig = self._first_profile(needs_panel)
        self._unbind_theme: Unsubscribe | None = None
        self._switching_to: str | None = None
        self._window_manager = WindowManager({})
        self._quit_controller = ApplicationQuitController(
            app,
            send_quit=lambda: self._dispatcher.dispatch(app_quit()),
            ask_to_quit=self._ask_to_quit if confirm_quit else None,
            parent=app,
        )
        relative_pointer = cast("RelativePointer | None", self._services.find("wayland_relative_pointer"))
        register_window_actions(self._dispatcher, self._window_manager, relative_pointer)
        register_display_recovery(self._dispatcher, self._window_manager)
        self._pointer_drag = PointerDragRouter(self._window_manager, relative_pointer)
        self._pointer_drag.register(self._dispatcher)
        decoders = APP_ACTION_DECODERS
        self._dispatcher.register_action(APP_QUIT, decoders[APP_QUIT], self._quit, when_idle=True)
        self._dispatcher.register_action(PROFILE_SWITCH, decoders[PROFILE_SWITCH], self._switch_profile, when_idle=True)
        self._dispatcher.register_action(PROFILE_START, decoders[PROFILE_START], self._start_switched_profile, when_idle=True)
        # The panel actions wait for an idle queue, so one sent back mid-switch runs after profile.start.
        self._dispatcher.register_action(
            SECURE_INPUT_PANEL_PREPARE, decoders[SECURE_INPUT_PANEL_PREPARE], self._prepare_secure_input_panel, when_idle=True
        )
        self._dispatcher.register_action(
            SECURE_INPUT_PANEL_RELEASE, decoders[SECURE_INPUT_PANEL_RELEASE], self._release_secure_input_panel, when_idle=True
        )
        self._dispatcher.register_action(
            LINUX_OPEN_PERMISSION_SETUP, decoders[LINUX_OPEN_PERMISSION_SETUP], self._open_permission_setup
        )
        self._dispatcher.add_event_handler(WINDOW_CLOSE_REQUESTED, self._default_close)

    @property
    def profile(self) -> ProfileConfig:
        return self._profile

    def start(self) -> int:
        """Start the profile, services, and startup windows, then run the Qt event loop.

        Startup and a profile switch show start windows the same way. At
        startup that runs outside a queue drain, which is safe because
        building a window never drains: a binding that fails while it is
        bound posts its report. Shutdown closes the queue, then stops the
        profile, so its callbacks never see teardown. The shutdown steps are registered first: when a step of
        starting fails, they run before the error is raised.
        """

        self._quit_controller.register_quit_callback(self._dispatcher.close)
        self._quit_controller.register_quit_callback(self.engine.profile.stop)
        for service in self._services.services():
            self._quit_controller.register_quit_callback(service.stop)
        self._quit_controller.register_quit_callback(self._window_manager.close_all)
        try:
            self._dispatcher.dispatch(self._system_theme())
            self._activate(self._profile)
            for service in self._services.autostart_services():
                service.start(self._dispatcher)
            self._show_start_windows()
            for failure in self._config.failures:
                self._dispatcher.dispatch(config_failed(failure.source, failure.message, self._config.source))
        except BaseException:
            self._quit_controller.shutdown(1)
            raise
        self._quit_controller.install_signal_handlers()
        if self._keyboard in self._services.autostart_services():
            QTimer.singleShot(0, self._keyboard.publish_status)
        return self._app.exec()

    def _report_system_theme(self) -> None:
        self._dispatcher.post(self._system_theme())

    def _system_theme(self) -> RuntimeEvent:
        system = self._theme.system
        return system_theme_changed(system.style, installed_styles(), system.colors())

    def _first_profile(self, needs_panel: bool) -> ProfileConfig:
        """The last profile used when the root config saves it and it can still run here, or the active one."""

        saved = self._saved_state.profile if self._saved_state is not None and self._root.save_profile else None
        if saved is None:
            return self._root.active
        profile = self._root.profiles.get(saved)
        if profile is None or (needs_panel and not _has_panel(profile)):
            _logger.warning("Starting profile %s: the last profile used, %s, cannot start here", self._root.active_profile, saved)
            return self._root.active
        return profile

    def _window_factory(self, profile: ProfileConfig, window_id: str) -> WindowFactory:
        window_config = profile.window(window_id)

        def build() -> RuntimeWindow:
            return build_profile_window(window_config, self.engine, attachments=self._attachments.for_window(window_id))

        return build

    def _activate(self, profile: ProfileConfig) -> None:
        """Start ``profile``: its state and callbacks, theme, attachments, and window factories.

        No window is built here; the caller shows the profile's windows.
        """

        self._profile = profile
        engine = self.engine
        engine.profile.start(profile, self._saved_state.values(profile.id) if self._saved_state is not None else None)
        for path, value in running_profile(list(self._root.profiles), profile.id, self._context).items():
            self._dispatcher.dispatch(*engine.profile.set_observed(path, value))
        theme = profile.theme
        self._unbind_theme = engine.bindings.bind(
            theme.decode,
            "theme",
            lambda values, _previous: self._theme.apply(values),
            fallback=theme.initial,
        )
        self._attachments.start(profile)
        self._window_manager.set_factories({window.id: self._window_factory(profile, window.id) for window in profile.windows})

    def _deactivate(self) -> None:
        """Tear the running profile down: callbacks, held keys, theme, attachments, then windows.

        This is the one place a profile stops while the app keeps running.
        Held keys are released because the profile that latched them, and
        its record of the latch, are gone.
        """

        self.engine.profile.stop()
        self._keyboard.reset_state()
        if self._unbind_theme is not None:
            self._unbind_theme()
            self._unbind_theme = None
        self._attachments.stop()
        self._window_manager.close_all()
        # Until the next profile starts, a window action fails instead of building an old window.
        self._window_manager.set_factories({})

    def _switch_profile(self, arguments: ProfileSwitchArguments) -> MessageResult:
        """Tear the running profile down and send ``profile.start`` for the requested one.

        Both actions run once nothing else is waiting, so the reports of the
        closing windows reach no profile. A switch requested while one is in
        progress only replaces its target: the last one requested starts.
        """

        target = self._root.profiles.get(arguments.profile)
        if target is None:
            raise ValueError(f"No profile named {arguments.profile!r} in the root config")
        self._refuse_without_panel(target)
        if self._switching_to is not None:
            self._switching_to = target.id
            return []
        if target is self._profile:
            return []
        self._deactivate()
        self._switching_to = target.id
        return [profile_start()]

    def _start_switched_profile(self, arguments: EmptyArguments) -> MessageResult:
        """Start the profile a switch is moving to.

        Each window it shows on start with ``keep_position`` is built at the
        position a window with the same ID last reported. If it fails to build, the previous profile
        starts again, with its own variables back at their defaults, and the
        failure is reported as ``action.failed``. If tearing the failed
        profile down or starting the previous one fails too, no profile could
        run, so the app shuts down with exit code 1, as when startup fails.
        """

        del arguments
        if self._switching_to is None:
            raise ValueError("No profile switch is in progress")
        target = self._root.profiles[self._switching_to]
        self._switching_to = None
        previous = self._profile
        try:
            self._activate(target)
            self._show_start_windows()
        except Exception as error:
            _logger.exception("Failed to build profile %s; building %s again", target.id, previous.id)
            try:
                self._deactivate()
                self._activate(previous)
                self._show_start_windows()
            except Exception:
                _logger.exception(
                    "Profile %s could not start again after %s failed (%s); quitting", previous.id, target.id, error
                )
                self._quit_controller.shutdown(1)
                return []
            raise
        if self._saved_state is not None and self._root.save_profile:
            self._saved_state.save_profile(target.id)
        return []

    def _refuse_without_panel(self, target: ProfileConfig) -> None:
        """Reject a switch that would leave a prepared lock-screen panel without a window."""

        if self._panel_prepared and not _has_panel(target):
            raise ValueError(f"Profile {target.id!r} has no secure_input_panel attachment for the prepared lock-screen panel")

    def _show_start_windows(self) -> None:
        """Show the running profile's start windows, each with ``keep_position`` where a window with its ID last was,
        and a prepared panel."""

        state = self.engine.profile.state
        for window_config in self._profile.windows:
            if not window_config.show_on_start or not self._show_startup_windows:
                continue
            window = self._window_manager.get_or_create(window_config.id)
            position = state.get(("windows", window_config.id, "position"))
            if window_config.keep_position and position is not None:
                window.restore_position(position["x"], position["y"])  # type: ignore[index]
            self._window_manager.show(window_config.id)
        if self._panel_prepared:
            self._window_manager.show(self._secure_input_panel_window()).set_close_enabled(False)

    def _ask_to_quit(self, reason: QuitReason) -> None:
        """Ask the running profile to confirm a quit, or quit when it does not handle quit requests."""

        if APP_QUIT_REQUESTED in self._profile.on:
            self._dispatcher.dispatch(app_quit_requested(reason))
        else:
            self._dispatcher.dispatch(app_quit())

    def _default_close(self, event: WindowCloseRequestedArguments) -> MessageResult:
        """Apply Qt's close rule unless the window turned it off with ``default_close``.

        Closing the window closes it; closing the last visible window asks to
        quit instead. Profile handlers for ``window.close_requested`` run too.
        """

        window = self._window_manager.get(event.window_id)
        # A window that was never built has no current values yet, so it follows its load-time ones.
        default_close = (
            window.default_close if window is not None else self._profile.window(event.window_id).values.initial.default_close
        )
        if not default_close:
            return []
        others_visible = any(
            window.isVisible() for window in self._window_manager.all_windows() if window.window_id != event.window_id
        )
        if others_visible:
            return [window_close(event.window_id)]
        self._quit_controller.request_quit(QuitReason.WINDOW_CLOSED)
        return []

    def _quit(self, arguments: AppQuitArguments) -> MessageResult:
        """Shut down; the action runs once nothing else is waiting, so every earlier request finishes first."""

        self._quit_controller.shutdown(arguments.exit_code)
        return []

    def _open_permission_setup(self, arguments: EmptyArguments) -> MessageResult:
        del arguments
        return [linux_permission_setup_opened(open_permission_setup_terminal())]

    def _secure_input_panel_window(self) -> str:
        window_id = self._attachments.secure_input_panel_window
        if window_id is None:
            raise RuntimeError("The active profile has no secure_input_panel attachment")
        return window_id

    def _prepare_secure_input_panel(self, arguments: EmptyArguments) -> MessageResult:
        """Start keyboard output and show the profile's lock-screen window.

        Only prepare and release change whether the panel is prepared. Both
        run once the queue is idle; one that runs while a profile switch waits
        for ``profile.start`` sends itself again, so it runs once the new
        profile is up. A prepared panel is shown again, in case the profile
        hid or closed its window. Keyboard output that cannot start fails the preparation, so
        the supervisor hears ``ERROR`` instead of a panel that cannot type.
        """

        del arguments
        if self._switching_to is not None:
            return [secure_input_panel_prepare()]
        window_id = self._secure_input_panel_window()
        if self._panel_prepared:
            self._window_manager.show(window_id).set_close_enabled(False)
            return [secure_input_panel_prepared()]
        try:
            self._keyboard.start(self._dispatcher)
            if not self._keyboard.ready:
                raise RuntimeError(f"Keyboard output is unavailable: {self._keyboard.status_text}")
            self._keyboard.publish_status()
            window = self._window_manager.show(window_id)
            window.set_close_enabled(False)
        except Exception:
            try:
                self._window_manager.close(window_id)
            except Exception:
                _logger.exception("Failed to close a partially prepared secure input panel")
            try:
                self._keyboard.shutdown()
            except Exception:
                _logger.exception("Failed to shut down keyboard output after panel preparation failed")
            raise
        self._panel_prepared = True
        return [secure_input_panel_prepared()]

    def _release_secure_input_panel(self, arguments: EmptyArguments) -> MessageResult:
        """Close the panel while retaining this KWin input-method connection."""

        del arguments
        if self._switching_to is not None:
            # Like prepare, it waits for the profile a switch is starting.
            return [secure_input_panel_release()]
        window_id = self._secure_input_panel_window()
        if not self._panel_prepared:
            return [secure_input_panel_released()]
        self._panel_prepared = False
        try:
            self._keyboard.reset_state()
        finally:
            self._window_manager.close(window_id)
        return [secure_input_panel_released()]
