from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest


REPO_ROOT = Path(__file__).resolve().parent.parent
WINDOWS_PACKAGING = REPO_ROOT / "packaging" / "windows"


# Runs one function of the installer's administrator script, without the rest of the script.
PROTECT = """
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile($env:ADMIN_SCRIPT, [ref]$null, [ref]$null)
$function = $ast.Find({ param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
    $node.Name -eq 'Protect-MachineConfiguration' }, $true)
Invoke-Expression $function.Extent.Text
Protect-MachineConfiguration
"""


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows file permissions")
class TestMachineConfiguration:
    def _protect(self, program_data: Path) -> subprocess.CompletedProcess[str]:
        # A module path inherited from PowerShell 7 would keep Windows PowerShell from loading its own modules.
        env = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
        env |= {"ProgramData": str(program_data), "ADMIN_SCRIPT": str(WINDOWS_PACKAGING / "development-admin.ps1")}
        command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", PROTECT]
        return subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)

    def test_only_administrators_may_write_the_shared_config(self, tmp_path: Path) -> None:
        for _ in range(2):
            result = self._protect(tmp_path)
            assert result.returncode == 0, result.stderr

        listing = subprocess.run(["icacls", str(tmp_path / "axidev-osk")], capture_output=True, text=True).stdout
        rights = [line.rsplit(":", 1)[1] for line in listing.splitlines() if ":(" in line]
        assert sorted(rights) == ["(OI)(CI)(F)", "(OI)(CI)(F)", "(OI)(CI)(RX)"], listing

    def test_a_config_someone_else_put_there_stops_the_install(self, tmp_path: Path) -> None:
        planted = tmp_path / "axidev-osk" / "config.lua"
        planted.parent.mkdir()
        planted.write_text("return {}", encoding="utf-8")
        # The users group.
        subprocess.run(["icacls", str(planted), "/setowner", "*S-1-5-32-545"], check=True, capture_output=True)

        result = self._protect(tmp_path)

        assert result.returncode != 0
        assert "does not belong to the administrators" in " ".join(result.stderr.split())

    def test_rights_given_before_the_install_are_taken_back(self, tmp_path: Path) -> None:
        config = tmp_path / "axidev-osk" / "config.lua"
        config.parent.mkdir()
        config.write_text("return {}", encoding="utf-8")
        for path in (config.parent, config):
            subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:F"], check=True, capture_output=True)
            subprocess.run(["icacls", str(path), "/setowner", "*S-1-5-32-544"], check=True, capture_output=True)

        result = self._protect(tmp_path)

        assert result.returncode == 0, result.stderr
        for path, expected in ((config.parent, ["(OI)(CI)(F)", "(OI)(CI)(F)", "(OI)(CI)(RX)"]), (config, ["(I)(F)", "(I)(F)", "(I)(RX)"])):
            listing = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout
            assert sorted(line.rsplit(":", 1)[1].strip() for line in listing.splitlines() if ":(" in line) == expected, listing

    def test_a_link_in_place_of_the_folder_stops_the_install(self, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "axidev-osk"), str(elsewhere)], check=True, capture_output=True)

        result = self._protect(tmp_path)

        assert result.returncode != 0
        assert "is a link" in " ".join(result.stderr.split())


class TestWindowsPackaging:
    def test_manifest_requests_uiaccess_without_elevation(self) -> None:
        manifest = ElementTree.parse(WINDOWS_PACKAGING / "axidev-osk.manifest")
        requested_level = manifest.find(
            ".//{urn:schemas-microsoft-com:asm.v3}requestedExecutionLevel"
        )

        assert requested_level is not None
        assert requested_level.attrib["level"] == "asInvoker"
        assert requested_level.attrib["uiAccess"] == "true"

    def test_pyinstaller_spec_enables_uiaccess(self) -> None:
        spec_path = WINDOWS_PACKAGING / "axidev-osk.spec"
        spec_tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
        executable_call = next(
            node
            for node in ast.walk(spec_tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "EXE"
        )
        keywords = {keyword.arg: keyword.value for keyword in executable_call.keywords}

        assert isinstance(keywords["uac_uiaccess"], ast.Constant)
        assert keywords["uac_uiaccess"].value is True
        assert "icon" in keywords

    def test_application_icon_assets_are_packaged(self) -> None:
        assets = REPO_ROOT / "src" / "axidev_osk" / "assets"

        assert (assets / "axidev-osk.svg").is_file()
        assert (assets / "axidev-osk.ico").is_file()

    def test_accessibility_resource_dll_is_packaged(self) -> None:
        resource_source = WINDOWS_PACKAGING / "axidev-osk-resources.rc"
        resource_dll = WINDOWS_PACKAGING / "axidev-osk-resources.dll"
        build_script = WINDOWS_PACKAGING / "build-resources.ps1"
        spec = (WINDOWS_PACKAGING / "axidev-osk.spec").read_text(encoding="utf-8")

        assert '101 "Axidev OSK Development"' in resource_source.read_text(encoding="utf-8")
        assert '102 "Axidev OSK development on-screen keyboard."' in resource_source.read_text(encoding="utf-8")
        assert resource_dll.read_bytes()[:2] == b"MZ"
        assert build_script.is_file()
        assert 'resources_dll = Path(SPECPATH) / "axidev-osk-resources.dll"' in spec
        assert '(str(resources_dll), ".")' in spec

    def test_release_bootstrap_uses_latest_release_source(self) -> None:
        bootstrap = (
            WINDOWS_PACKAGING / "axidev-osk-windows-install.ps1"
        ).read_text(encoding="utf-8")

        assert "/releases/latest/download" in bootstrap
        assert "axidev-osk-source.zip" in bootstrap
        assert 'vendor\\axidev-io-python' in bootstrap
        assert "refs/heads/main" not in bootstrap

    def test_release_workflow_publishes_windows_bootstrap(self) -> None:
        workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8"
        )
        release_builder = (
            REPO_ROOT / "packaging" / "linux" / "build_support" / "payload.py"
        ).read_text(encoding="utf-8")

        assert "files: dist/linux/release-assets/*" in workflow
        assert "axidev-osk-windows-install.ps1" in release_builder

    def test_development_installer_manages_start_menu_shortcut_transaction(self) -> None:
        admin_script = (WINDOWS_PACKAGING / "development-admin.ps1").read_text(encoding="utf-8")
        install_script = (WINDOWS_PACKAGING / "install-development.ps1").read_text(encoding="utf-8")
        uninstall_script = (WINDOWS_PACKAGING / "uninstall-development.ps1").read_text(encoding="utf-8")

        assert 'GetFolderPath("Programs")' in install_script
        assert 'GetFolderPath("Programs")' in uninstall_script
        assert 'New-Object -ComObject "WScript.Shell"' in admin_script
        assert "$ShortcutNewPath" in admin_script
        assert "$ShortcutOldPath" in admin_script
        assert "Remove-Item -LiteralPath $ShortcutPath" in admin_script

    def test_development_installer_registers_one_accessibility_application(self) -> None:
        admin_script = (WINDOWS_PACKAGING / "development-admin.ps1").read_text(encoding="utf-8")
        install_script = (WINDOWS_PACKAGING / "install-development.ps1").read_text(encoding="utf-8")

        assert '"Axidev_AxidevOSK_Development_v1.0"' in admin_script
        assert "SecureDesktopAccommodation" not in admin_script
        assert "StartParams" not in admin_script
        assert "--secure-desktop" not in admin_script
        assert "Install-AccessibilityRegistration" in admin_script
        for property_name in (
            "ApplicationName",
            "Description",
            "ATExe",
            "StartExe",
            "Profile",
            "SimpleProfile",
            "TerminateOnDesktopSwitch",
        ):
            assert f'-Name "{property_name}"' in admin_script
        assert "Backup-AccessibilityRegistration" in admin_script
        assert "Restore-AccessibilityRegistration" in admin_script
        registration_function = admin_script.split("function Install-AccessibilityRegistration", 1)[1].split(
            "function New-StartMenuShortcut", 1
        )[0]
        assert (
            registration_function.index("Remove-Item -LiteralPath $RegistrationPath")
            < registration_function.index("New-Item -ItemType Directory -Path $RegistrationPath")
        )
        assert "Enable-AxidevAccessibilityAutoStart" in install_script
        assert install_script.count("-Verb RunAs") == 1
        assert 'Join-Path $TransactionPath "ready"' in install_script
        assert 'Join-Path $TransactionPath "commit"' in install_script
        assert 'Join-Path $TransactionPath "rollback"' in install_script

    def test_development_installer_signs_and_registers_resource_dll(self) -> None:
        admin_script = (WINDOWS_PACKAGING / "development-admin.ps1").read_text(encoding="utf-8")
        install_script = (WINDOWS_PACKAGING / "install-development.ps1").read_text(encoding="utf-8")

        assert '$ResourceDllName = "axidev-osk-resources.dll"' in install_script
        assert "Path = $BundledResourcePath" in install_script
        assert 'Description = "resource DLL"' in install_script
        assert 'Assert-ExpectedSignature $sourceResourceDll "resource DLL"' in admin_script
        assert '(Join-Path $NewPath $ResourceDllName) "resource DLL" -RequireTrusted' in admin_script
        assert "function Assert-TrustedSignature" not in admin_script
        assert '-Value "@$resourcePath,-101"' in admin_script
        assert '-Value "@$resourcePath,-102"' in admin_script

    def test_development_uninstaller_removes_only_axidev_auto_start(self) -> None:
        admin_script = (WINDOWS_PACKAGING / "development-admin.ps1").read_text(encoding="utf-8")
        uninstall_script = (WINDOWS_PACKAGING / "uninstall-development.ps1").read_text(encoding="utf-8")

        assert "Disable-AxidevAccessibilityAutoStart" in uninstall_script
        assert "$_ -ne $NormalRegistrationName" in uninstall_script
        assert 'Join-Path $AccessibilityRoot "osk"' not in uninstall_script
        assert uninstall_script.rindex("Disable-AxidevAccessibilityAutoStart") < uninstall_script.index("$AdminProcess = Start-Process")
        uninstall_block = admin_script.split('if ($Mode -eq "Uninstall")', 1)[1].split(
            "if (-not $SourceDirectory", 1
        )[0]
        assert uninstall_block.index("Remove-Item -LiteralPath $RegistrationPath") < uninstall_block.index("Stop-AxidevOsk")
        assert "Restore-AccessibilityRegistration $TransactionPath" in uninstall_block
        assert 'Join-Path $TransactionPath "restore-configuration"' in uninstall_block
        assert 'Join-Path $NativeStage "restore-configuration"' in uninstall_script
