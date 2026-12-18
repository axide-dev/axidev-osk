from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import pytest


BUILD_SUPPORT = Path(__file__).resolve().parents[1] / "packaging" / "linux" / "build_support"
sys.path.insert(0, str(BUILD_SUPPORT))

import payload  # noqa: E402
import vm  # noqa: E402
from common import sha256  # noqa: E402


LAUNCH_PATH = BUILD_SUPPORT.parent / "resources" / "launch.py"
INSTALLER_PATH = BUILD_SUPPORT.parent / "install.sh"
SOURCE_INSTALLER_PATH = BUILD_SUPPORT.parent / "install-from-source.sh"
LAUNCH_SPEC = importlib.util.spec_from_file_location("axidev_osk_linux_launch", LAUNCH_PATH)
assert LAUNCH_SPEC is not None and LAUNCH_SPEC.loader is not None
launch = importlib.util.module_from_spec(LAUNCH_SPEC)
LAUNCH_SPEC.loader.exec_module(launch)


class TestLinuxPackaging:
    def test_source_install_preserves_the_invoking_user(self) -> None:
        installer = SOURCE_INSTALLER_PATH.read_text(encoding="utf-8")
        documentation = (BUILD_SUPPORT.parent / "README.md").read_text(encoding="utf-8")

        assert 'target_user="${SUDO_USER:-${USER:-}}"' in installer
        assert "./packaging/linux/install-from-source.sh" in documentation
        assert "sudo ./packaging/linux/install-from-source.sh" not in documentation

    @pytest.mark.skipif(not sys.platform.startswith("linux"), reason="requires Linux Bash and GNU tar")
    def test_installer_rejects_archive_links_before_extraction(self) -> None:
        installer = INSTALLER_PATH.read_text(encoding="utf-8")
        validator = installer.split("validate_archive_paths() {", 1)[1].split(
            "\n}\n\nstage_payload()", 1
        )[0]
        validator = "validate_archive_paths() {" + validator + "\n}\n"
        with TemporaryDirectory() as temporary:
            archive = Path(temporary) / "payload.tar.gz"
            with tarfile.open(archive, "w:gz") as bundle:
                link = tarfile.TarInfo("axidev-osk/bin/axidev-osk")
                link.type = tarfile.SYMTYPE
                link.linkname = "/bin/true"
                bundle.addfile(link)

            completed = subprocess.run(
                [
                    "bash",
                    "-c",
                    f'die() {{ printf "%s\\n" "$*" >&2; exit 1; }}\n'
                    f'{validator}\nvalidate_archive_paths "$1"',
                    "bash",
                    str(archive),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

        assert completed.returncode != 0
        assert "unsupported archive member" in completed.stderr

    def test_vm_docs_require_visible_manual_acceptance(self) -> None:
        documentation = (BUILD_SUPPORT.parent / "README.md").read_text(encoding="utf-8")

        assert "manual acceptance test" in documentation
        assert "Do not replace the GTK display with `-display none`" in documentation
        assert "it must report the profile as untested" in documentation
        assert "GitHub issue #35" in documentation
        assert "hides the keyboard in the workspace switcher" in documentation

    def test_upgrade_releases_parent_lock_before_starting_new_installer(self) -> None:
        installer = INSTALLER_PATH.read_text(encoding="utf-8")

        assert installer.index("flock -u 9") < installer.index('bash "${temp}/${INSTALLER_NAME}"')

    def test_rollback_verifies_retained_payload_before_swap(self) -> None:
        installer = INSTALLER_PATH.read_text(encoding="utf-8")

        assert installer.index('"${BACKUP_PREFIX}/bin/axidev-osk" --verify-runtime') < installer.index('mv "${INSTALL_PREFIX}" "${temporary}"')

    def test_payload_replacement_warns_about_running_plasma_processes(self) -> None:
        installer = INSTALLER_PATH.read_text(encoding="utf-8")

        assert "processes started before this payload replacement still use the previous code" in installer
        assert "Log out or reboot before testing the Plasma login or lock-screen integration" in installer
        assert installer.count("warn_replaced_processes\n") == 2

    def test_vm_cloud_config_authorizes_test_key(self) -> None:
        public_key = "ssh-ed25519 test-key test-comment"

        cloud_config = vm._cloud_config("hyprland", public_key, "a" * 64)

        assert public_key in cloud_config
        assert "axidev-osk-install install" in cloud_config
        assert "--checksum " + "a" * 64 in cloud_config
        assert "1920x1080@60" in cloud_config
        assert "monitor = Virtual-1,1920x1080@60,auto,1" in cloud_config
        assert "scale    = 1" in cloud_config
        assert "hl.exec_cmd(\\\"/usr/local/bin/axidev-osk\\\")" in cloud_config
        assert "mount -t 9p -o trans=virtio,ro" in cloud_config
        assert cloud_config.index("mount -t 9p") < cloud_config.index("pacman -Syu")
        assert cloud_config.index("modprobe uinput") < cloud_config.index("pacman -Syu")
        assert "umount /run/axidev-osk-install-source" in cloud_config
        assert "[systemd-run, --on-active=5s, --unit=axidev-osk-vm-reboot, systemctl, reboot]" in cloud_config
        assert "mounts:" not in cloud_config
        assert "\\'" not in cloud_config

    def test_kde_profile_installs_its_display_manager(self) -> None:
        assert "plasmalogin.service" in " ".join(vm._desktop_commands("kde"))

    def test_xdg_desktops_configure_installed_autostart(self, subtests: pytest.Subtests) -> None:
        for profile in ("kde", "gnome", "lightdm-x11"):
            with subtests.test(profile=profile):
                cloud_config = vm._cloud_config(profile, "ssh-ed25519 test", "a" * 64)
                assert "axidev-osk linux setup-autostart --user axidev" in cloud_config

        hyprland = vm._cloud_config("hyprland", "ssh-ed25519 test", "a" * 64)
        assert "linux setup-autostart" not in hyprland

    def test_supported_profiles_configure_their_greeter(self, subtests: pytest.Subtests) -> None:
        expected = {
            "hyprland": "greetd",
            "kde": "plasma-login",
            "lightdm-x11": "lightdm",
        }
        for profile, manager in expected.items():
            with subtests.test(profile=profile):
                cloud_config = vm._cloud_config(profile, "ssh-ed25519 test", "a" * 64)
                assert f"axidev-osk linux setup-greeter --manager {manager}" in cloud_config

        gnome = vm._cloud_config("gnome", "ssh-ed25519 test", "a" * 64)
        assert "linux setup-greeter" not in gnome

    def test_lightdm_profile_installs_xorg_and_xfce(self) -> None:
        commands = " ".join(vm._desktop_commands("lightdm-x11"))

        assert "lightdm-gtk-greeter" in commands
        assert "xorg-server" in commands
        assert "xorg-xrandr" in commands
        assert "xfce4" in commands
        assert "display-setup-script" in commands

    def test_vm_prepare_install_source_archives_payload_and_installer(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            payload_tree = root / "payload"
            launcher = payload_tree / "bin" / "axidev-osk"
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes(b"launcher")
            (payload_tree / "release.json").write_text("{}\n", encoding="utf-8")

            with patch.object(vm, "VM_ROOT", root / "vm"):
                checksum = vm._prepare_install_source("hyprland", payload_tree)
                source = vm.VM_ROOT / "hyprland" / vm.INSTALL_SOURCE_NAME

            archive = source / vm.PAYLOAD_ARCHIVE_NAME
            assert checksum == sha256(archive)
            assert (source / vm.INSTALLER_NAME).is_file()
            with tarfile.open(archive) as bundle:
                assert "axidev-osk/bin/axidev-osk" in bundle.getnames()

    def test_vm_prepare_recreates_existing_writable_disk(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            details = {
                "image": "base.qcow2",
                "url": "https://example.test/base",
                "sha256": "a" * 64,
            }
            namespace = SimpleNamespace(profile="hyprland", payload=str(root / "payload"))
            machine = root / "vm" / "hyprland"
            machine.mkdir(parents=True)
            disk = machine / "disk.qcow2"
            seed = machine / "seed.iso"
            known_hosts = machine / "known_hosts"
            cloud_init = machine / "cloud-init"
            disk.write_bytes(b"old disk")
            seed.write_bytes(b"old seed")
            known_hosts.write_text("old host key\n", encoding="utf-8")
            cloud_init.mkdir()
            old_cloud_init = cloud_init / "old-state"
            old_cloud_init.write_text("stale\n", encoding="utf-8")

            with (
                patch.object(vm, "VM_ROOT", root / "vm"),
                patch.object(vm, "_profile", return_value=details),
                patch.object(vm, "_prepare_test_key", return_value="ssh-ed25519 test"),
                patch.object(vm, "_prepare_install_source", return_value="b" * 64),
                patch.object(
                    vm,
                    "download",
                    side_effect=lambda _url, path, _checksum: path,
                ),
                patch.object(vm, "require_commands"),
                patch.object(vm, "run") as run,
            ):
                result = vm.prepare_vm(namespace)

            assert result == 0
            assert not disk.exists()
            assert not seed.exists()
            assert not known_hosts.exists()
            assert not old_cloud_init.exists()
            assert run.call_args_list[0].args[0][:3] == ["qemu-img", "create", "-f"]

    def test_vm_ssh_command_uses_profile_port_and_cached_key(self) -> None:
        command = vm._ssh_command("kde", {"ssh_port": 22222}, ["--", "uname", "-a"])

        assert str(vm.CACHED_PRIVATE_KEY) in command
        assert "22222" in command
        assert command[-2:] == ["uname", "-a"]

    def test_release_lock_does_not_pin_host_qt(self) -> None:
        lock_path = BUILD_SUPPORT.parent / "release-lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))

        assert "qt" not in lock
        assert "layer_shell_qt" not in lock
        assert "compliance_sources" not in lock

    def test_runtime_gate_accepts_supported_qt_versions(self) -> None:
        assert launch._require_supported_qt("Qt", "6.7.0") == (6, 7, 0)
        assert launch._require_supported_qt("Qt", "6.9.3") == (6, 9, 3)

    def test_runtime_gate_rejects_unsupported_qt_versions(self, subtests: pytest.Subtests) -> None:
        for version in ("6.6.9", "7.0.0"):
            with subtests.test(version=version), pytest.raises(
                SystemExit, match="unsupported"
            ):
                launch._require_supported_qt("Qt", version)

    def test_repository_source_archives_include_tracked_submodule_files(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"
            source = root / "vendor" / "backend.c"
            output.mkdir()
            source.parent.mkdir()
            source.write_bytes(b"tracked source\n")
            completed = SimpleNamespace(stdout=b"vendor/backend.c\0")

            with (
                patch.object(payload, "ROOT", root),
                patch.object(payload.subprocess, "run", return_value=completed),
            ):
                versioned, stable = payload._repository_source_archives(output, "1.2.3")

            assert stable.is_file()
            assert versioned.read_bytes() == stable.read_bytes()
            with zipfile.ZipFile(versioned) as archive:
                assert archive.read("axidev-osk/vendor/backend.c") == b"tracked source\n"

    def test_release_assets_use_checksums_without_signing(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"

            def build_test_payload(namespace: SimpleNamespace) -> int:
                payload_tree = Path(namespace.output) / payload.PAYLOAD_NAME
                payload_tree.mkdir(parents=True)
                (payload_tree / "release.json").write_text("{}\n", encoding="utf-8")
                return 0

            def build_test_sources(assets: Path, version: str) -> tuple[Path, Path]:
                versioned = assets / f"axidev-osk-{version}-source.zip"
                stable = assets / "axidev-osk-source.zip"
                versioned.write_bytes(b"versioned source")
                stable.write_bytes(b"stable source")
                return versioned, stable

            namespace = SimpleNamespace(output=str(output), engine="docker")
            with (
                patch.object(payload, "build_payload", side_effect=build_test_payload),
                patch.object(payload, "project_version", return_value="1.2.3"),
                patch.object(
                    payload,
                    "_repository_source_archives",
                    side_effect=build_test_sources,
                ),
            ):
                result = payload.build_release(namespace)

            assets = output / "release-assets"
            manifest = (assets / "SHA256SUMS").read_text(encoding="utf-8")
            assert result == 0
            assert not (assets / "SHA256SUMS.minisig").exists()
            assert "MINISIGN" not in (assets / "axidev-osk-install").read_text()
            for filename in (
                "axidev-osk-1.2.3-linux-x86_64.tar.gz",
                "axidev-osk-linux-x86_64.tar.gz",
                "axidev-osk-1.2.3-source.zip",
                "axidev-osk-source.zip",
                "axidev-osk-install",
                "axidev-osk-windows-install.ps1",
            ):
                assert f"{sha256(assets / filename)}  {filename}\n" in manifest

    def test_release_tag_must_match_project_version(self) -> None:
        namespace = SimpleNamespace(
            output=None,
            engine="docker",
            release_version="v2.0.0",
        )
        with (
            patch.object(payload, "project_version", return_value="1.2.3"),
            patch.object(payload, "build_payload") as build_payload,
            pytest.raises(payload.BuildError, match="does not match"),
        ):
            payload.build_release(namespace)

        build_payload.assert_not_called()
