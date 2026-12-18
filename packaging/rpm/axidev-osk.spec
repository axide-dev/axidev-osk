Name:           axidev-osk
Version:        0.21.0
Release:        1%{?dist}
Summary:        On-screen keyboard overlay for Windows and Linux

License:        GPL-3.0-only AND MIT
URL:            https://github.com/axide-dev/axidev-osk
Source0:        %{url}/releases/download/v%{version}/axidev-osk-%{version}-source.zip
# Fedora builds its python3-lupa with LuaJIT, and configs need Lua 5.4.
Source1:        https://files.pythonhosted.org/packages/05/35/93b5f5a0475c7512c35f580bc8476c1098f41348cf5e5606a67a797e960c/lupa-2.9.tar.gz

BuildArch:      x86_64

BuildRequires:  gcc
BuildRequires:  python3-devel
BuildRequires:  python3-setuptools
BuildRequires:  pyproject-rpm-macros
BuildRequires:  pkgconfig(libinput)
BuildRequires:  pkgconfig(libudev)
BuildRequires:  pkgconfig(xkbcommon)

Conflicts:      python3-lupa

Requires:       python3-pyside6
Requires:       qt6-qtwayland
Requires:       layer-shell-qt
Requires:       libinput
Requires:       systemd-libs
Requires:       libxkbcommon

%description
Axidev OSK is an on-screen keyboard overlay with real keyboard event emission,
modifier latching, and Wayland layer-shell support where available.

This package currently builds and ships the vendored axidev-io Python bindings
and lupa with its own Lua 5.4 inside the same RPM. The long-term packaging direction is to split axidev-io
into its own Python package once it is published independently.

%prep
%autosetup -n axidev-osk -a 1
rm -r lupa-2.9/third-party/{lua51,lua52,lua53,lua55,luajit20,luajit21}

%build
pushd lupa-2.9
LUPA_USE_BUNDLE=true %pyproject_wheel
popd
pushd vendor/axidev-io-python
%pyproject_wheel
popd
%pyproject_wheel

%install
pushd lupa-2.9
%pyproject_install
popd
pushd vendor/axidev-io-python
%pyproject_install
popd
%pyproject_install

# The lupa wheel also carries the sources its module was built from.
rm %{buildroot}%{python3_sitearch}/lupa/*.{c,pyx}

install -Dpm0644 packaging/linux/resources/70-axidev-io-uinput.rules \
    %{buildroot}%{_udevrulesdir}/70-axidev-io-uinput.rules

%post
getent group uinput >/dev/null || groupadd -r uinput
udevadm control --reload-rules >/dev/null 2>&1 || :
udevadm trigger /dev/uinput >/dev/null 2>&1 || :

%postun
if [ "$1" -eq 0 ]; then
    if [ "$(readlink /etc/udev/rules.d/70-axidev-io-uinput.rules 2>/dev/null || :)" = "/dev/null" ]; then
        rm -f /etc/udev/rules.d/70-axidev-io-uinput.rules
    fi
    rm -f %{_udevrulesdir}/70-axidev-io-uinput.rules
    udevadm control --reload-rules >/dev/null 2>&1 || :
    udevadm trigger /dev/uinput >/dev/null 2>&1 || :
fi

%files
%license LICENSE
%license vendor/axidev-io-python/LICENSE
%license lupa-2.9/LICENSE.txt
%doc README.md
%{_bindir}/axidev-osk
%{python3_sitelib}/axidev_osk
%{python3_sitelib}/axidev_osk-*.dist-info
%{python3_sitearch}/axidev_io
%{python3_sitearch}/axidev_io-*.dist-info
%{python3_sitearch}/lupa
%{python3_sitearch}/lupa-*.dist-info
%{_udevrulesdir}/70-axidev-io-uinput.rules

%changelog
* Fri Dec 18 2026 Axidev <contact@axide.dev> - 0.21.0-1
- Release Axidev OSK 0.21.0.

* Fri Dec 18 2026 Axidev <contact@axide.dev> - 0.20.0-1
- Release Axidev OSK 0.20.0.

* Sun Nov 08 2026 Axidev <contact@axide.dev> - 0.19.0-1
- Release Axidev OSK 0.19.0.

* Mon Oct 05 2026 Axidev <contact@axide.dev> - 0.18.1-1
- Release Axidev OSK 0.18.1.

* Wed Sep 09 2026 Axidev <contact@axide.dev> - 0.18.0-1
- Release Axidev OSK 0.18.0.

* Wed Aug 26 2026 Axidev <contact@axide.dev> - 0.17.3-1
- Release Axidev OSK 0.17.3.

* Mon Aug 24 2026 Axidev <contact@axide.dev> - 0.17.2-1
- Release Axidev OSK 0.17.2.

* Sun Aug 23 2026 Axidev <contact@axide.dev> - 0.17.1-1
- Release Axidev OSK 0.17.1.

* Sun Aug 23 2026 Axidev <contact@axide.dev> - 0.17.0-1
- Release Axidev OSK 0.17.0.

* Fri Aug 21 2026 Axidev <contact@axide.dev> - 0.16.0-1
- Release Axidev OSK 0.16.0.

* Sun May 03 2026 Axidev <contact@axide.dev> - 0.12.0-1
- Add initial RPM packaging recipe.
