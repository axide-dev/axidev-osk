from __future__ import annotations

import ast
from pathlib import Path
from xml.etree import ElementTree


REPO_ROOT = Path(__file__).resolve().parent.parent
WINDOWS_PACKAGING = REPO_ROOT / "packaging" / "windows"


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
