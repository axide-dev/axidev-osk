from __future__ import annotations

import math

import pytest

from axidev_osk.messages import DataMap, MessageResult, RuntimeAction, RuntimeEvent
from axidev_osk.runtime.app_messages import window_move_by, window_show
from axidev_osk.runtime.dispatcher import ACTION_FAILED, ActionFailedArguments, Dispatcher

from support import expect_logs, has_pending


def _identity(arguments: DataMap) -> DataMap:
    return arguments


class TestRuntimeMessage:
    def test_action_copies_nested_arguments(self) -> None:
        source = {"nested": {"items": ["first"]}}

        action = RuntimeAction("test.copy", source)
        source["nested"]["items"].append("changed")

        assert action.arguments == {"nested": {"items": ["first"]}}

    def test_messages_reject_non_native_data(self) -> None:
        with pytest.raises(TypeError, match="unsupported value tuple"):
            RuntimeAction("test.invalid", {"value": (1, 2)})  # type: ignore[dict-item]
        with pytest.raises(TypeError, match="keys must be strings"):
            RuntimeEvent("test.invalid", {1: "value"})  # type: ignore[dict-item]
        with pytest.raises(ValueError, match="finite numbers"):
            RuntimeAction("test.invalid", {"value": math.inf})

    def test_names_must_be_lowercase_and_namespaced(self, subtests: pytest.Subtests) -> None:
        for name in ("invalid", "Invalid.name", "invalid-name.value"):
            with subtests.test(name=name), pytest.raises(ValueError, match="dot-separated"):
                RuntimeAction(name, {})

    def test_duplicate_registration_is_rejected_and_keeps_the_first_handler(self) -> None:
        dispatcher = Dispatcher()
        calls: list[str] = []

        def first(_arguments: DataMap) -> MessageResult:
            calls.append("first")
            return []

        dispatcher.register_action("test.once", _identity, first)
        with pytest.raises(ValueError, match="already registered"):
            dispatcher.register_action("test.once", _identity, first)

        dispatcher.dispatch(RuntimeAction("test.once", {}))

        assert calls == ["first"]

    def test_a_dispatched_batch_runs_in_order_before_follow_ups(self) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []

        def run(arguments: DataMap) -> MessageResult:
            name = str(arguments["name"])
            order.append(name)
            return [RuntimeAction("test.step", {"name": f"{name}-child"})] if name in {"a", "b"} else []

        dispatcher.register_action("test.step", _identity, run)
        dispatcher.dispatch(RuntimeAction("test.step", {"name": "a"}), RuntimeAction("test.step", {"name": "b"}))

        assert order == ["a", "b", "a-child", "b-child"]

    def test_follow_ups_returned_as_a_generator_run(self) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []

        def run(arguments: DataMap) -> MessageResult:
            name = str(arguments["name"])
            order.append(name)
            return (RuntimeAction("test.step", {"name": child}) for child in ("b", "c") if name == "a")

        dispatcher.register_action("test.step", _identity, run)
        dispatcher.dispatch(RuntimeAction("test.step", {"name": "a"}))

        assert order == ["a", "b", "c"]

    def test_a_closed_dispatcher_drops_waiting_and_later_messages(self, caplog: pytest.LogCaptureFixture) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []

        def run(arguments: DataMap) -> MessageResult:
            name = str(arguments["name"])
            order.append(name)
            if name == "close":
                dispatcher.close()
                return [RuntimeAction("test.step", {"name": "follow-up"})]
            return []

        dispatcher.register_action("test.step", _identity, run)
        with expect_logs(caplog, "INFO", "axidev_osk.runtime.dispatcher"):
            dispatcher.dispatch(
                RuntimeAction("test.step", {"name": "close"}), RuntimeAction("test.step", {"name": "waiting"})
            )
            dispatcher.dispatch(RuntimeAction("test.step", {"name": "later"}))

        assert order == ["close"]
        assert not has_pending(dispatcher)

    def test_handler_results_keep_fifo_order(self) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []
        dispatcher.register_event("test.first", _identity)
        dispatcher.register_event("test.second", _identity)

        def action_handler(_arguments: DataMap) -> MessageResult:
            order.append("action")
            return [RuntimeEvent("test.first", {}), RuntimeEvent("test.second", {})]

        def first_handler(_arguments: DataMap) -> MessageResult:
            order.append("first")
            return [RuntimeEvent("test.second", {"source": "first"})]

        def second_handler(arguments: DataMap) -> MessageResult:
            order.append(str(arguments.get("source", "second")))
            return []

        dispatcher.register_action("test.start", _identity, action_handler)
        dispatcher.add_event_handler("test.first", first_handler)
        dispatcher.add_event_handler("test.second", second_handler)

        dispatcher.dispatch(RuntimeAction("test.start", {}))

        assert order == ["action", "first", "second", "first"]

    def test_action_decode_failure_emits_arguments_and_continues(self) -> None:
        dispatcher = Dispatcher()
        failures: list[ActionFailedArguments] = []

        def decode(_arguments: DataMap) -> DataMap:
            raise ValueError("bad field")

        def unused(_arguments: DataMap) -> MessageResult:
            pytest.fail("invalid action reached its handler")

        def record_failure(arguments: ActionFailedArguments) -> MessageResult:
            failures.append(arguments)
            return []

        dispatcher.register_action("test.failure", decode, unused)
        dispatcher.add_event_handler(ACTION_FAILED, record_failure)

        dispatcher.dispatch(RuntimeAction("test.failure", {"secret": "included"}))

        assert len(failures) == 1
        assert failures[0].action == "test.failure"
        assert failures[0].arguments == {"secret": "included"}
        assert failures[0].stage == "decode"
        assert failures[0].exception_type == "ValueError"
        assert failures[0].message == "bad field"

    def test_unknown_action_emits_action_failed(self) -> None:
        dispatcher = Dispatcher()
        failures: list[ActionFailedArguments] = []

        def record_failure(arguments: ActionFailedArguments) -> MessageResult:
            failures.append(arguments)
            return []

        dispatcher.add_event_handler(ACTION_FAILED, record_failure)

        dispatcher.dispatch(RuntimeAction("test.missing", {"value": 1}))

        assert failures[0].stage == "lookup"
        assert failures[0].arguments == {"value": 1}

    def test_action_handler_failure_emits_action_failed(self) -> None:
        dispatcher = Dispatcher()
        failures: list[ActionFailedArguments] = []

        def fail(_arguments: DataMap) -> MessageResult:
            raise RuntimeError("handler broke")

        def record_failure(arguments: ActionFailedArguments) -> MessageResult:
            failures.append(arguments)
            return []

        dispatcher.register_action("test.execute", _identity, fail)
        dispatcher.add_event_handler(ACTION_FAILED, record_failure)

        dispatcher.dispatch(RuntimeAction("test.execute", {"value": 2}))

        assert failures[0].stage == "execute"
        assert failures[0].arguments == {"value": 2}

    def test_invalid_handler_result_does_not_enqueue_partial_results(self) -> None:
        dispatcher = Dispatcher()
        handled: list[str] = []
        failures: list[ActionFailedArguments] = []

        def invalid_result(_arguments: DataMap) -> MessageResult:
            return [RuntimeEvent("test.followup", {}), object()]  # type: ignore[list-item]

        def record_followup(_arguments: DataMap) -> MessageResult:
            handled.append("followup")
            return []

        def record_failure(arguments: ActionFailedArguments) -> MessageResult:
            failures.append(arguments)
            return []

        dispatcher.register_event("test.followup", _identity)
        dispatcher.add_event_handler("test.followup", record_followup)
        dispatcher.add_event_handler(ACTION_FAILED, record_failure)
        dispatcher.register_action("test.partial", _identity, invalid_result)

        dispatcher.dispatch(RuntimeAction("test.partial", {}))

        assert handled == []
        assert failures[0].stage == "execute"

    def test_builtin_constructor_validates_arguments_immediately(self) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            window_show("")
        with pytest.raises(TypeError, match="must be an integer"):
            window_move_by("window:keyboard", 1.5, 0)  # type: ignore[arg-type]

    def test_event_handler_failure_still_runs_the_other_handlers_and_the_queue(self, caplog: pytest.LogCaptureFixture) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []
        dispatcher.register_event("test.source", _identity)
        dispatcher.register_event("test.followup", _identity)

        def enqueue_followup(_arguments: DataMap) -> MessageResult:
            order.append("first")
            return [RuntimeEvent("test.followup", {})]

        def fail(_arguments: DataMap) -> MessageResult:
            raise RuntimeError("broken handler")

        def skipped(_arguments: DataMap) -> MessageResult:
            order.append("skipped")
            return []

        def followup(_arguments: DataMap) -> MessageResult:
            order.append("followup")
            return []

        dispatcher.add_event_handler("test.source", enqueue_followup)
        dispatcher.add_event_handler("test.source", fail)
        dispatcher.add_event_handler("test.source", skipped)
        dispatcher.add_event_handler("test.followup", followup)

        with expect_logs(caplog, "ERROR", "axidev_osk.runtime.dispatcher"):
            dispatcher.dispatch(RuntimeEvent("test.source", {}))

        assert order == ["first", "skipped", "followup"]

    def test_idle_actions_wait_for_the_queue_and_run_in_arrival_order(self) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []

        def step(arguments: DataMap) -> MessageResult:
            name = str(arguments["name"])
            order.append(name)
            if name == "idle-a":
                return [RuntimeAction("test.step", {"name": "after-a"})]
            return []

        dispatcher.register_action("test.step", _identity, step)
        dispatcher.register_action("test.idle", _identity, step, when_idle=True)
        dispatcher.dispatch(
            RuntimeAction("test.idle", {"name": "idle-a"}),
            RuntimeAction("test.idle", {"name": "idle-b"}),
            RuntimeAction("test.step", {"name": "plain"}),
        )

        assert order == ["plain", "idle-a", "after-a", "idle-b"]
        assert not has_pending(dispatcher)

    def test_idle_actions_wait_for_messages_from_other_threads(self) -> None:
        dispatcher = Dispatcher()
        order: list[str] = []

        def idle(arguments: DataMap) -> MessageResult:
            del arguments
            order.append("idle")
            return []

        def step(arguments: DataMap) -> MessageResult:
            order.append(str(arguments["name"]))
            return []

        dispatcher.register_action("test.idle", _identity, idle, when_idle=True)
        dispatcher.register_action("test.step", _identity, step)
        dispatcher.post(RuntimeAction("test.step", {"name": "posted"}))
        dispatcher.dispatch(RuntimeAction("test.idle", {}))

        assert order == ["posted", "idle"]

    def test_posted_messages_wait_for_the_wake_outside_a_drain(self) -> None:
        dispatcher = Dispatcher()
        wakes: list[None] = []
        order: list[str] = []
        dispatcher.set_wake(lambda: wakes.append(None))
        dispatcher.register_action("test.step", _identity, lambda arguments: order.append(str(arguments["name"])) or [])

        dispatcher.post(RuntimeAction("test.step", {"name": "posted"}))

        assert (order, len(wakes)) == ([], 1)
        dispatcher.process_pending()
        assert order == ["posted"]

    def test_unbounded_drain_warns_every_ten_thousand_messages_without_stopping(self, caplog: pytest.LogCaptureFixture) -> None:
        dispatcher = Dispatcher()
        handled = 0

        def repeat(_arguments: DataMap) -> MessageResult:
            nonlocal handled
            handled += 1
            if handled >= 20_001:
                return []
            return [RuntimeAction("test.repeat", {})]

        dispatcher.register_action("test.repeat", _identity, repeat)

        with expect_logs(caplog, "WARNING", "axidev_osk.runtime.dispatcher") as logs:
            dispatcher.dispatch(RuntimeAction("test.repeat", {}))

        assert handled == 20_001
        assert len(logs) == 2
        assert "10000 messages" in logs[0]
        assert "20000 messages" in logs[1]
