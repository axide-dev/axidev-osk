# Debian Packaging

This directory contains a Debian packaging template under `debian/`.

The package builds these wheels from source:

- `axidev-io` from `vendor/axidev-io-python`
- `axidev-osk` from the repository root
- `lupa` from its own source archive, with the Lua 5.4 it carries, because Debian builds `python3-lupa` with LuaJIT

The package conflicts with `python3-lupa`, since both install the `lupa` module.

`axidev-io` is bundled for now. The intended long-term shape is a separate `python3-axidev-io` package once it is independently published.

## Local Build

Debian tooling expects the `debian/` directory at the source root, and `debian/rules` expects the unpacked `lupa` source beside it. From a clean source tree:

```bash
cp -a packaging/deb/debian ./debian
sudo apt install debhelper dh-python python3-all-dev python3-build \
    python3-installer python3-setuptools python3-wheel gcc pkg-config \
    libinput-dev libudev-dev libxkbcommon-dev
curl --fail --location --output lupa.tar.gz \
    https://files.pythonhosted.org/packages/05/35/93b5f5a0475c7512c35f580bc8476c1098f41348cf5e5606a67a797e960c/lupa-2.9.tar.gz
echo "885a3c95ff7fad998bced6c576c69fa69ce6e245239a209be4693e9c8110fd6f  lupa.tar.gz" | sha256sum --check
tar -xzf lupa.tar.gz
dpkg-buildpackage -us -uc
```

## Runtime Dependencies

The package depends on the system `python3-pyside6.*` modules it uses, `qt6-wayland`, and `layer-shell-qt`. They are intentionally not bundled so PySide6, Qt6, and layer-shell-qt come from the same ABI family.

## uinput Permissions

The post-install script ensures the `uinput` group exists, reloads udev, and tells the user to run `axidev-osk linux setup-permissions`. It does not choose a desktop user automatically because package maintainer scripts run as root without reliable user context.
