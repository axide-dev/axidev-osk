from __future__ import annotations

from axidev_osk.services.keyboard.io import AxidevIoKeyboardBackend


class TestKeyboardIoPermission:
    def test_permission_text_uses_axidev_osk_cli(self) -> None:
        backend = AxidevIoKeyboardBackend()

        text = backend.permission_setup_text

        assert "axidev-osk linux setup-permissions" in text
        assert "Run that command from a real terminal so sudo can prompt there." in text
        assert "sg uinput -c axidev-osk" in text
