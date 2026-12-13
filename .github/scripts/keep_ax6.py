#!/usr/bin/env python3
"""Reapply this fork's device policy after importing upstream build sources."""

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
DEVICES = {"redmi_ax6_immwrt", "redmi_ax6_libwrt"}
REQUIRED_PACKAGES = {
    "tailscale", "luci-app-firewall", "flock",
    "frps", "luci-app-frps", "luci-i18n-frps-zh-cn",
    "nlbwmon", "luci-app-nlbwmon", "luci-i18n-nlbwmon-zh-cn",
}
OVERLAY_PACKAGES = {
    "mosdns", "luci-app-mosdns", "luci-i18n-mosdns-zh-cn",
    "geo2txt", "v2ray-geoip", "v2ray-geosite",
}
EXCLUDED_PACKAGES = {
    "luci-app-netwiz", "luci-i18n-netwiz-zh-cn",
    "easytier", "lucky", "oaf", "open-app-filter", "kmod-oaf",
    "luci-app-easytier", "luci-app-lucky", "luci-app-oaf", "luci-app-passwall",
    "luci-i18n-easytier-zh-cn", "luci-i18n-lucky-zh-cn",
    "luci-i18n-oaf-zh-cn", "luci-i18n-passwall-zh-cn",
    "smartdns", "luci-app-smartdns",
    "luci-i18n-smartdns-zh-cn",
    "vlmcsd", "luci-app-vlmcsd", "luci-i18n-vlmcsd-zh-cn",
    "luci-app-wol", "luci-i18n-wol-zh-cn",
    "vnstat2", "vnstati2", "luci-app-vnstat2", "luci-i18n-vnstat2-zh-cn",
}


def apply_package_policy(core):
    # Remove upstream selections everywhere before applying the fork's required
    # and excluded packages, including overrides in device configs/fragments.
    for path in (core / "deconfig").rglob("*.config"):
        lines = path.read_text(encoding="utf-8").splitlines()
        filtered = []
        for line in lines:
            match = re.match(r"(?:# )?CONFIG_PACKAGE_([^= ]+)", line)
            if match and any(
                match[1] == package or match[1].startswith(package + "_")
                for package in EXCLUDED_PACKAGES | REQUIRED_PACKAGES | OVERLAY_PACKAGES
            ):
                continue
            if line.startswith("CONFIG_EASYTIER_"):
                continue
            if line in {"# Fork policy: required applications", "# Fork policy: excluded applications", "# Fork policy: removable overlay applications"}:
                continue
            filtered.append(line)
        path.write_text("\n".join(filtered) + "\n", encoding="utf-8", newline="\n")

    base = core / "deconfig/compile_base.config"
    source = base.read_text(encoding="utf-8").rstrip()
    source += "\n\n# Fork policy: required applications\n"
    source += "".join(f"CONFIG_PACKAGE_{package}=y\n" for package in sorted(REQUIRED_PACKAGES))
    source += "\n# Fork policy: removable overlay applications\n"
    source += "".join(f"CONFIG_PACKAGE_{package}=m\n" for package in sorted(OVERLAY_PACKAGES))
    source += "\n# Fork policy: excluded applications\n"
    source += "".join(f"CONFIG_PACKAGE_{package}=n\n" for package in sorted(EXCLUDED_PACKAGES))
    base.write_text(source, encoding="utf-8", newline="\n")

    (core / "deconfig/common/proxy.config").unlink(missing_ok=True)
    for path in (core / "compilecfg").glob("*.ini"):
        source = path.read_text(encoding="utf-8")
        source = re.sub(
            r"^CONFIG_FRAGMENTS=(.*)$",
            lambda match: "CONFIG_FRAGMENTS=" + ",".join(
                part.strip() for part in match[1].split(",")
                if part.strip() and part.strip() != "proxy"
            ),
            source, flags=re.M,
        )
        path.write_text(source, encoding="utf-8", newline="\n")


def main():
    core = ROOT / "wrt_core"
    # Keep the AX6 entry points across the upstream directory migration.
    for incoming, local, consumer in (
        ("deconfig/common/compile_base.config", "deconfig/compile_base.config", ROOT / "build.sh"),
        ("modules/feed_fixes.sh", "modules/feed_source_fixes.sh", core / "update.sh"),
        ("files/uci-defaults/992_set-wifi-uci.sh", "patches/992_set-wifi-uci.sh", core / "modules/default_settings.sh"),
    ):
        if (core / incoming).exists():
            (core / incoming).replace(core / local)
            consumer.write_text(consumer.read_text().replace(incoming, local), newline="\n")
    common = core / "modules/lib/common.sh"
    common.write_text(common.read_text().replace(" uci-defaults/992_set-wifi-uci.sh ", " "), newline="\n")
    for device in DEVICES:
        for directory, suffix in (("compilecfg", ".ini"), ("deconfig", ".config")):
            path = core / directory / (device + suffix)
            if not path.is_file():
                raise RuntimeError(f"Upstream no longer supplies required AX6 configuration: {path}")

    wifi = core / "patches/992_set-wifi-uci.sh"
    source = wifi.read_text(encoding="utf-8")
    functions = []
    for name in ("configure_wifi", "redmi_ax6_wifi_cfg"):
        matches = re.findall(rf"^{name}\(\) \{{\n.*?^\}}", source, re.M | re.S)
        if len(matches) != 1:
            raise RuntimeError(f"Unexpected upstream Wi-Fi layout: {name}")
        functions.append(matches[0])

    functions[0] = functions[0].replace(".disabled='0'", ".disabled='1'")
    functions[0] = functions[0].replace("now_encryption=$(uci -q get ", "now_encryption=$(uci get ")
    functions[1] = functions[1].replace("'Redmi_AX6_5G'", "'YangWrt'").replace("'Redmi_AX6'", "'YangWrt'")

    # Do not let new upstream devices reappear in the local build menu.
    for path in (core / "compilecfg").glob("*.ini"):
        if path.stem not in DEVICES:
            path.unlink()
    for path in (core / "deconfig").glob("*.config"):
        if path.stem not in DEVICES | {"compile_base"}:
            path.unlink()

    apply_package_policy(core)
    remove_netwiz(core)
    apply_factory_defaults(core)
    apply_status_menu_policy(core)
    apply_upnp_policy(core)
    apply_overlay_build_hook()

    wifi.write_text(
        re.sub(r'^board_name=.*$', 'board_name=$(cat /tmp/sysinfo/board_name)',
               source.split("configure_wifi() {", 1)[0], flags=re.M)
        + "\n\n".join(functions)
        + '\n\ncase "${board_name}" in\n'
        + 'redmi,ax6 | \\\n\tredmi,ax6-stock)\n\tredmi_ax6_wifi_cfg\n\t;;\n'
        + '*)\n\texit 0\n\t;;\nesac\n\n'
        + '# uci-defaults runs in S10boot, before S19dnsmasq and S20network.\n'
        + '# Starting network here loses the interface event needed to enable DHCP.\n'
        + '# Commit only; S20network will apply the configuration.\n'
        + 'uci commit wireless\n',
        encoding="utf-8",
        newline="\n",
    )



def remove_netwiz(core):
    """Do not fetch, require or enable the first-run wizard after upstream sync."""
    for relative in ("modules/custom_feed.sh", "modules/verify.sh"):
        path = core / relative
        source = path.read_text(encoding="utf-8")
        source = re.sub(r'^.*https://github\.com/huchd0/luci-app-netwiz\.git.*\n', '', source, flags=re.M)
        source = re.sub(r'\bluci-app-netwiz[ \t]+', '', source)
        path.write_text(source, encoding="utf-8", newline="\n")

    path = core / "modules/feed_source_fixes.sh"
    source = path.read_text(encoding="utf-8")
    source = re.sub(r'^fix_netwiz_permissions\(\) \{\n.*?^\}\n\n*', '', source, flags=re.M | re.S)
    path.write_text(source, encoding="utf-8", newline="\n")
    path = core / "update.sh"
    source = path.read_text(encoding="utf-8")
    source = re.sub(r'^[ \t]*fix_netwiz_permissions[ \t]*\n', '', source, flags=re.M)
    path.write_text(source, encoding="utf-8", newline="\n")


def apply_status_menu_policy(core):
    path = core / "update.sh"
    source = path.read_text(encoding="utf-8")
    marker = '    # YangWrt status menus (managed by keep_ax6.py)'
    if marker not in source:
        anchor = '    update_menu_location\n'
        if source.count(anchor) != 1:
            raise RuntimeError("Cannot locate upstream LuCI menu customization stage")
        source = source.replace(anchor, anchor + marker + '\n'
            + '    python3 "$BASE_PATH/../.github/scripts/prune_status_menus.py" "$BUILD_DIR/feeds/luci"\n')
    path.write_text(source, encoding="utf-8", newline="\n")


def apply_upnp_policy(core):
    lease_patch = "999-change-default-leaseduration.patch"
    (core / "patches" / lease_patch).write_bytes((ROOT / ".github/defaults" / lease_patch).read_bytes())
    path = core / "update.sh"
    source = path.read_text(encoding="utf-8")
    hook = '    python3 "$BASE_PATH/../.github/scripts/fix_upnp_fullcone.py" "$BUILD_DIR"\n'
    if hook not in source:
        anchor = '    fix_miniupnpd\n'
        if source.count(anchor) != 1:
            raise RuntimeError("Cannot locate miniupnpd feed synchronization stage")
        source = source.replace(anchor, anchor + hook)
    path.write_text(source, encoding="utf-8", newline="\n")


def apply_overlay_build_hook():
    build = ROOT / "build.sh"
    source = build.read_text(encoding="utf-8")
    marker = "# YangWrt removable MosDNS (managed by keep_ax6.py)"
    if marker not in source:
        anchor = 'make -j$(($(nproc) + 1)) || make -j1 V=s'
        if source.count(anchor) != 1:
            raise RuntimeError("Cannot locate upstream firmware build command")
        source = source.replace(anchor, anchor + '\n\n' + marker + '\n'
            + 'python3 "$REPO_ROOT/.github/scripts/mosdns_overlay.py" "$PWD"\n'
            + 'make -j$(($(nproc) + 1)) || make -j1 V=s\n')
    build.write_text(source, encoding="utf-8", newline="\n")


def apply_factory_defaults(core):
    update = core / "update.sh"
    source = update.read_text(encoding="utf-8")
    source, count = re.subn(r'^LAN_ADDR="[^"]*"$', 'LAN_ADDR="10.10.10.254"', source, flags=re.M)
    if count != 1:
        raise RuntimeError("Cannot locate upstream LAN_ADDR setting")
    update.write_text(source, encoding="utf-8", newline="\n")

    defaults = ROOT / ".github/defaults/9999_yangwrt_defaults"
    (core / "patches/9999_yangwrt_defaults").write_bytes(defaults.read_bytes())
    fixes = core / "modules/default_settings.sh"
    source = fixes.read_text(encoding="utf-8")
    marker = '    # YangWrt factory defaults (managed by keep_ax6.py)'
    if marker not in source:
        anchor = '    install -Dm544 "$BASE_PATH/files/uci-defaults/991_custom_settings" "$BUILD_DIR/package/base-files/files/etc/uci-defaults/991_custom_settings"'
        if source.count(anchor) != 1:
            raise RuntimeError("Cannot locate upstream default-settings installation")
        block = '''
    # YangWrt factory defaults (managed by keep_ax6.py)
    local defaults="$BASE_PATH/../.github/defaults" etc="$BUILD_DIR/package/base-files/files/etc"
    install -Dm755 "$defaults/upnp-restore" "$etc/firewall.d/upnp-restore"
    install -Dm755 "$defaults/upnp-reconcile" "$etc/firewall.d/upnp-reconcile"
    install -Dm755 "$defaults/99_yangwrt_upnp" "$etc/uci-defaults/99_yangwrt_upnp"
    install -Dm755 "$BASE_PATH/patches/9999_yangwrt_defaults" "$BUILD_DIR/package/base-files/files/etc/uci-defaults/9999_yangwrt_defaults"
    local dispatcher="$BUILD_DIR/feeds/luci/modules/luci-base/ucode/dispatcher.uc"
    if [ ! -f "$dispatcher" ] || ! grep -qE "duser: '(root|admin)'" "$dispatcher"; then
        echo "Error: unsupported LuCI default-login layout" >&2
        return 1
    fi
    sed -i "s/duser: 'root'/duser: 'admin'/g" "$dispatcher"
'''
        source = source.replace(anchor, anchor + "\n" + block)
    fixes.write_text(source, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
