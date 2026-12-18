from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from axidev_osk.platform import kwin_input_panel


class TestKWinInputPanel:
    @pytest.fixture(autouse=True)
    def _forget_clients(self) -> Iterator[None]:
        yield
        kwin_input_panel._clients.clear()

    def test_select_output_matches_qt_screen_name(self) -> None:
        first = kwin_input_panel._Output(10, 100, "HDMI-A-1")
        selected = kwin_input_panel._Output(11, 101, "DP-1")

        assert kwin_input_panel._select_output((first, selected), "DP-1") is selected

    def test_select_output_rejects_unknown_qt_screen(self) -> None:
        output = kwin_input_panel._Output(10, 100, "HDMI-A-1")

        with pytest.raises(
            kwin_input_panel.KWinInputPanelError,
            match="available outputs: HDMI-A-1",
        ):
            kwin_input_panel._select_output((output,), "DP-1")

    def test_client_is_reused_for_rebuilt_windows_on_one_display(self) -> None:
        library = Mock()
        client = Mock()
        with patch.object(kwin_input_panel, "_InputPanelClient", return_value=client) as build:
            first = kwin_input_panel._client_for_display(library, 42)
            second = kwin_input_panel._client_for_display(library, 42)

        assert first is client
        assert second is client
        build.assert_called_once_with(library, 42)

    def test_attachment_releases_proxy_once(self) -> None:
        client = Mock()
        attachment = kwin_input_panel.KWinInputPanelAttachment(client, 99)

        attachment.close()
        attachment.close()

        client.destroy_proxy.assert_called_once_with(99)

    def test_failed_client_initialization_removes_listener_proxies(self) -> None:
        library = Mock()
        library.wl_proxy_marshal_flags.return_value = 77
        library.wl_proxy_add_listener.return_value = 0
        protocol = SimpleNamespace(registry=kwin_input_panel._WlInterface())

        with (
            patch.object(kwin_input_panel, "_Protocol", return_value=protocol),
            patch.object(
                kwin_input_panel._InputPanelClient,
                "_roundtrip",
                side_effect=kwin_input_panel.KWinInputPanelError("roundtrip failed"),
            ),
            pytest.raises(
                kwin_input_panel.KWinInputPanelError,
                match="roundtrip failed",
            ),
        ):
            kwin_input_panel._InputPanelClient(library, 42)

        destroyed = [call.args[0].value for call in library.wl_proxy_destroy.call_args_list]
        assert destroyed == [77]
