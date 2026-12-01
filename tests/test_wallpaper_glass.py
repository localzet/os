import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WallpaperGlassTests(unittest.TestCase):
    def test_extension_metadata_has_a_non_null_dbus_url(self):
        metadata = json.loads((ROOT / "extensions/localzet-shell@localzet.com/metadata.json").read_text())
        self.assertEqual(metadata.get("url"), "https://github.com/localzet/os")

    def test_generator_creates_only_the_4k_wallpaper(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow unavailable in source-only checks")
        spec = importlib.util.spec_from_file_location(
            "executive_wallpaper", ROOT / "scripts/build-executive-wallpaper.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.png"
            pattern = Image.new("RGB", (1920, 1080))
            draw = ImageDraw.Draw(pattern)
            for x in range(0, 1920, 32):
                draw.rectangle((x, 0, x + 15, 1080), fill="white")
            pattern.save(source)
            output = root / "executive-dusk.jpg"
            module.render(source, output)
            with Image.open(output) as original:
                self.assertEqual(original.size, (3840, 2160))
            self.assertFalse(root.joinpath("executive-dusk-glass.jpg").exists())

    def test_experimental_wallpaper_allowlist_accepts_only_design_and_probe_assets(self):
        source = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        self.assertIn("executive-dusk\\.jpg|blur-probe\\.png", source)
        self.assertIn("LOCALZET_EXPERIMENTAL_GLASS", source)
        self.assertIn("LOCALZET_TEST_WALLPAPER", source)

    def test_runtime_uses_real_mutter_background_blur(self):
        wallpaper = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        for source in (wallpaper, dock):
            self.assertIn("new Shell.BlurEffect", source)
            self.assertIn("Shell.BlurMode.BACKGROUND", source)
            self.assertIn("add_effect_with_name", source)
        self.assertIn("EFFECT_RADIUS = 28", wallpaper)
        stylesheet = (ROOT / "extensions/localzet-shell@localzet.com/stylesheet.css").read_text()
        self.assertIn(".localzet-wallpaper-glass .popup-menu-content", stylesheet)
        self.assertIn(".localzet-wallpaper-glass-backdrop", stylesheet)
        self.assertIn("background-color: rgba(40, 24, 63, .62)", stylesheet)
        self.assertIn("background-color: rgba(40, 24, 63, .68)", stylesheet)
        self.assertIn("background-color: rgba(40, 24, 63, 0.70)", stylesheet)
        self.assertIn("background-color: transparent", stylesheet)
        self.assertIn(".localzet-launcher-popup.localzet-wallpaper-glass .popup-menu-content {\n    /* The stage-level backdrop", stylesheet)
        self.assertIn(".localzet-system-surface.localzet-wallpaper-glass .popup-menu-content {\n    /* The stage-level backdrop", stylesheet)
        self.assertNotIn(".localzet-wallpaper-glass .popup-menu-content {\n    background-color: #28183F", stylesheet)
        self.assertIn("EFFECT_BRIGHTNESS = 0.85", wallpaper)
        self.assertIn("name: EFFECT_NAME", wallpaper)
        self.assertIn("radius: 28", dock)
        self.assertIn("brightness: 0.85", dock)
        self.assertIn("name: 'localzet-dock-background-blur'", dock)
        self.assertNotIn("background-image", wallpaper)
        self.assertNotIn("executive-dusk-glass.jpg", wallpaper)
        self.assertIn("add_effect_with_name", wallpaper)
        self.assertIn("const effectActor = this._backdrop", wallpaper)
        self.assertIn("global.window_group.insert_child_above(this._backdrop, backgroundGroup)", wallpaper)
        self.assertIn("backgroundGroup instanceof Meta.BackgroundGroup", wallpaper)
        self.assertIn("hasStageAllocation(effectActor)", wallpaper)
        self.assertIn("const target = hasStageAllocation(this._menu.box) ? this._menu.box : this._menu.actor", wallpaper)
        self.assertIn("hasStageAllocation(target)", wallpaper)
        self.assertNotIn("this._menu.actor.add_effect", wallpaper)
        self.assertIn("effect.queue_repaint()", wallpaper)
        self.assertIn("effect.get_mode()", wallpaper)
        self.assertIn("add_effect_with_name", dock)
        self.assertIn("effect.queue_repaint()", dock)
        self.assertIn("effect.get_mode()", dock)

    def test_launcher_blur_is_attached_to_the_visible_popup_content_actor(self):
        source = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        self.assertIn("const effectActor = this._backdrop", source)
        self.assertIn("global.window_group.insert_child_above(this._backdrop, backgroundGroup)", source)
        self.assertIn("backgroundGroup instanceof Meta.BackgroundGroup", source)
        self.assertIn("const target = hasStageAllocation(this._menu.box) ? this._menu.box : this._menu.actor", source)
        self.assertIn("hasStageAllocation(target)", source)
        self.assertIn("hasStageAllocation(this._menu.box) ? this._menu.box : this._menu.actor", source)
        self.assertIn("hasStageAllocation(target) && hasStageAllocation(this._backdrop)", source)
        self.assertNotIn("this._menu.actor.add_effect", source)
        self.assertIn("effectActor.add_effect_with_name(EFFECT_NAME, effect)", source)
        self.assertIn("effectActor.set_position(localX, localY)", source)
        self.assertIn("effectActor.set_size(localEndX - localX, localEndY - localY)", source)
        self.assertIn("parent.get_transformed_position()", source)
        self.assertIn("const [scaleX, scaleY] = parent.get_scale()", source)
        self.assertIn("const [uiScaleX, uiScaleY] = Main.uiGroup.get_scale()", source)
        self.assertIn("zero-sized allocation in Mutter 50", source)
        self.assertNotIn("parent.get_transformed_size()", source)
        self.assertIn("this._menu.actor.add_style_class_name('localzet-wallpaper-glass')", source)
        self.assertIn("this._menu.box?.add_style_class_name('localzet-wallpaper-glass')", source)
        self.assertIn("this._menu.actor.remove_style_class_name('localzet-wallpaper-glass')", source)
        self.assertIn("this._menu.box?.remove_style_class_name('localzet-wallpaper-glass')", source)
        self.assertIn("actor.connect('notify::allocation', retry)", source)
        self.assertIn("GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 10", source)
        self.assertIn("(this._effectActor ?? this._backdrop)?.remove_effect", source)
        self.assertIn("this._backdrop?.destroy()", source)
        self.assertIn("this._backdrop.connect('destroy'", source)
        self.assertIn("this._backdrop = null", source)
        self.assertIn("never touches a disposed", source)

    def test_visual_smoke_proves_blur_and_preserves_low_frequency_wallpaper(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        self.assertIn("ImageFilter.GaussianBlur(radius=6)", smoke)
        self.assertIn("ImageChops.difference(base, base_low)", smoke)
        self.assertIn("ImageChops.difference(glass, glass_low)", smoke)
        self.assertIn("GNOME devkit has no working notification bus", smoke)
        self.assertIn("int(w*.30)", smoke)
        self.assertIn("int(w*.75)", smoke)
        self.assertIn("high_ratio >= .15", smoke)
        self.assertIn("low_ratio <= .20", smoke)
        self.assertIn("Two broad violet/orange fields survive blur", smoke)

    def test_installed_files_capture_checks_the_active_populated_window(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("Do not move the pointer", qemu)
        self.assertIn('prefix = b"LOCALZET_CANDIDATE_FILES_PNG "', qemu)
        self.assertIn("base64.b64decode(matches[0], validate=True)", qemu)
        self.assertNotIn('self.capture("files")', qemu)
        files_capture = qemu.split("if b\"LOCALZET_CANDIDATE_FILES_CAPTURE_READY\"", 1)[1].split(
            "if b\"LOCALZET_CANDIDATE_CONTAINERS_CAPTURE_READY\"", 1
        )[0]
        self.assertEqual(files_capture.count('["tesseract", str(path), "stdout", "-l", "eng"]'), 3)
        self.assertIn('"localzet visual fixture"', files_capture)
        self.assertIn('"metrics.csv"', files_capture)
        self.assertIn('"readme.md"', files_capture)
        self.assertIn("Installed Files drawable is not the populated Nautilus window", files_capture)

    def test_interactive_candidate_installs_ocr_for_files_evidence(self):
        workflow = (ROOT / ".github/workflows/interactive-install-candidate.yml").read_text()
        self.assertIn("python3-pil tesseract-ocr", workflow)

    def test_tray_bus_probe_precedes_devkit_extension_teardown(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        self.assertLess(smoke.index("gdbus call --session"), smoke.index("gnome-extensions disable"))
        self.assertLess(smoke.index("check-nectarlink-tray.py"), smoke.index("gnome-extensions disable"))
        self.assertLess(smoke.index("gnome-extensions list --active | grep -Fx localzet-shell@localzet.com"),
                        smoke.index("gnome-extensions disable"))
        self.assertEqual(smoke.count("gnome-extensions list --active | grep -Fx localzet-shell@localzet.com"), 1)

    def test_installed_iso_uses_same_nonopaque_glass_optical_gate(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("ImageChops.difference(base, base_low)", qemu)
        self.assertIn("ImageChops.difference(glass, glass_low)", qemu)
        self.assertIn("installed_glass_optical_region(x, y, width, height)", qemu)
        self.assertNotIn("int(width * .30)", qemu)
        self.assertNotIn("int(width * .75)", qemu)
        self.assertIn("high_ratio >= .15", qemu)
        self.assertIn("low_ratio <= .20", qemu)
        # The compact 360x225 probe scales to the same ~3.56 px checkerboard
        # on the 1280x800 guest desktop, keeping the optical gate unchanged.
        self.assertIn('probe = Image.new("RGB", (360, 225))', qemu)
        self.assertIn("for y in range(225)", qemu)
        self.assertIn("for x in range(360)", qemu)
        self.assertIn("base = (46, 36, 112) if x < 189 else (230, 120, 35)", qemu)
        self.assertIn("detail = (x + y) % 2", qemu)
        self.assertIn("quality=90, subsampling=0", qemu)
        self.assertIn("glass_probe_size <= 128 * 1024", qemu)

    def test_panel_and_dock_blur_wait_for_mapped_allocation(self):
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        panel = (ROOT / "extensions/localzet-shell@localzet.com/panel.js").read_text()
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        self.assertIn("hasStageAllocation(this._actor)", dock)
        self.assertIn("hasStageAllocation(this._panel)", panel)
        self.assertIn("this._panel.connect('notify::allocation'", panel)
        self.assertIn("this._scheduleMaterialRefresh()", dock)
        self.assertIn("wallpaperGlassUnavailableReason", panel)
        self.assertIn("const reason = wallpaperGlassUnavailableReason(", panel)
        for signal in ("'window-created'", "'window-closed'", "'notify::focus-window'",
                       "'active-workspace-changed'", "'monitors-changed'"):
            self.assertIn(signal, panel)
        self.assertIn("panel opaque fallback reason=high-contrast", panel)
        self.assertIn("panel opaque fallback reason=visible-windows:", smoke)
        self.assertIn("panel background effect restored", panel)

    def test_installed_panel_blur_is_disabled_over_real_application_windows(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("PANEL_OPAQUE_READY", qemu)
        self.assertIn("PANEL_RESTORED", qemu)
        self.assertIn("panel opaque fallback reason=visible-windows:", qemu)
        self.assertIn("panel background effect restored", qemu)
        self.assertIn("Localzet Dock: opaque fallback reason=visible-windows:", qemu)
        self.assertIn("Localzet Dock: material=compositor", qemu)
        self.assertIn("dock-or-panel-blur-remained-over-application-window", qemu)
        self.assertIn("dock-or-panel-blur-did-not-restore-after-window-close", qemu)

    def test_accessibility_and_performance_fallbacks_remain(self):
        source = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        for required in (
            "LOCALZET_DISABLE_GLASS",
            "high-contrast",
            "Main.sessionMode.isLocked",
            "Main.sessionMode.isGreeter",
            "watch(Main.sessionMode, 'updated')",
            "Main.overview.visible",
            "monitors.length !== 1",
            "scale_factor !== 1",
            "list_windows()",
        ):
            self.assertIn(required, source)


    def test_dock_fails_closed_before_rechecking_window_state(self):
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        self.assertIn("Main.sessionMode.connect('updated'", dock)
        self.assertIn("this._scheduleMaterialRefresh()", dock)
        self.assertIn("this._materialRefreshPending", dock)
        self.assertIn("this._clearMaterial()", dock)
        self.assertIn("global.display.connect('window-created'", dock)
        self.assertIn("Localzet Dock: overview hidden", dock)
        self.assertIn("Localzet Launcher: button=", dock)

    def test_launcher_anchor_geometry_is_remeasured_after_dock_relayout(self):
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        self.assertNotIn("_anchorGeometryLogged", dock)
        self.assertIn("this._anchor.connect('notify::allocation'", dock)
        self.assertIn("this._actor.connect('notify::allocation'", dock)
        self.assertIn("this._logAnchorBounds()", dock)
        self.assertIn("GLib.SOURCE_CONTINUE", dock)

    def test_installed_glass_geometry_is_logged_without_experimental_environment(self):
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        anchor = dock[dock.index("    _logAnchorBounds() {"):dock.index("    _clearMaterial() {")]
        self.assertIn("console.log('Localzet Launcher: button='", anchor)
        self.assertIn("GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50", anchor)
        self.assertIn("this._anchor.is_mapped()", anchor)
        self.assertIn("attempts < 40", anchor)
        self.assertNotIn("LOCALZET_EXPERIMENTAL_GLASS", anchor)

    def test_installed_glass_failure_emits_bounded_diagnostics(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("LOCALZET_GLASS_DIAG_EXTENSIONS", qemu)
        self.assertIn("LOCALZET_GLASS_DIAG_BUTTON", qemu)
        self.assertIn("LOCALZET_GLASS_DIAG_FAILURE", qemu)
        self.assertIn("tail -n 40", qemu)
        self.assertIn("Installed compositor glass diagnostic failed", qemu)

    def test_installed_glass_reads_fw_cfg_sysfs_size_not_raw_stat(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        start = qemu.index("glass_probe_dir=/sys/firmware/qemu_fw_cfg")
        end = qemu.index("wallpaper=/usr/share/backgrounds/localzet/executive-dusk.jpg", start)
        block = qemu[start:end]
        self.assertIn('glass_probe_size_file="$glass_probe_dir/size"', block)
        self.assertIn("tr -d '[:space:]' < \"$glass_probe_size_file\"", block)
        self.assertIn('timeout 10s head -c "$glass_probe_size" "$glass_probe_raw" > "$glass_probe"', block)
        self.assertNotIn('cat "$glass_probe_raw" > "$glass_probe"', block)
        self.assertIn('stat -c %s "$glass_probe"', block)
        self.assertIn('(( glass_probe_size > 1048576 ))', block)
        self.assertIn('od -An -tx1 -N3 "$glass_probe"', block)
        self.assertNotIn('[[ ! -s "$glass_probe_raw" ]]', block)
        self.assertIn('"name=opt/localzet/glassprobe,file={args.glass_fixture}"', qemu)

    def test_installed_glass_measures_broad_field_retention_not_border_lines(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("def _glass_field_ratio", qemu)
        self.assertIn("split = round(screen_width * 189 / 360)", qemu)
        self.assertIn("field_ratio <= .18", qemu)
        self.assertIn("field_ratio > .15", qemu)
        self.assertIn("low_ratio <= .20", qemu)

    def test_installed_high_contrast_fallback_is_captured_and_restored(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("gsettings_user set org.gnome.desktop.a11y.interface high-contrast true", qemu)
        self.assertIn("gsettings_user set org.gnome.desktop.a11y.interface high-contrast false", qemu)
        self.assertIn("Localzet Glass: opaque fallback launcher reason=high-contrast", qemu)
        self.assertIn("LOCALZET_CANDIDATE_GLASS_HIGH_CONTRAST_READY", qemu)
        self.assertIn("LOCALZET_CANDIDATE_GLASS_RESTORED", qemu)
        self.assertIn('self.capture("glass-high-contrast")', qemu)
        self.assertIn('self.capture("glass-restored")', qemu)
        self.assertIn("High-contrast mode retained wallpaper color", qemu)
        self.assertIn("Compositor glass did not restore after high-contrast mode", qemu)

    def test_glass_fallback_reason_is_privacy_safe_and_explicit(self):
        source = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        helper = source[source.index("export function wallpaperGlassUnavailableReason"):
                        source.index("export function wallpaperGlassAvailable")]
        self.assertIn("visible-windows:", helper)
        self.assertIn("'high-contrast'", helper)
        self.assertIn("'scale-factor'", helper)
        self.assertNotIn("get_title()", helper)
        self.assertNotIn("get_wm_class()", helper)

    def test_popup_disposal_guards_against_actor_use_after_free(self):
        source = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        self.assertIn("menu.actor.connect('destroy'", source)
        self.assertIn("if (this._boxDestroyId && this._menu.box)", source)
        self.assertIn("menu.box?.connect('destroy'", source)
        self.assertIn("_dispose()", source)
        self.assertIn("if (this._disposed)", source)
        self.assertIn("this._effect = null", source)
        self.assertIn("this._effectActor = null", source)

    def test_visual_smoke_uses_measured_launcher_and_current_panel_geometry(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        self.assertIn("Escape Escape", smoke)
        self.assertIn("Localzet Launcher: button=", smoke)
        self.assertIn("Launcher anchor is outside the current dock", smoke)
        self.assertIn("button_w / 2", smoke)
        self.assertIn("button_h / 2", smoke)
        self.assertIn("panel_x=$((width - 20))", smoke)
        self.assertNotIn("panel_x=$((width - 74))", smoke)
        self.assertIn("panel_y=67", smoke)
        self.assertIn("for attempt in $(seq 1 12)", smoke)
        self.assertIn("Quick Settings compositor blur did not attach", smoke)


    def test_wallpaper_only_date_menu_is_captured_before_real_windows(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        date_menu = smoke.index('Localzet Glass: wallpaper compositor effect active dateMenu')
        network = smoke.index('Localzet Quick Actions: opened com.localzet.Network.desktop')
        tray = smoke.index('check-nectarlink-tray.py')
        self.assertLess(date_menu, network)
        self.assertLess(network, tray)
        self.assertNotIn('network_pids=', smoke)
        self.assertNotIn('nautilus_pids=', smoke)
        self.assertNotIn('xdotool key alt+F4', smoke)
        self.assertNotIn('xdotool key --clearmodifiers alt+F4', smoke)


    def test_compositor_branch_runs_the_unified_installed_candidate(self):
        workflow = (ROOT / ".github/workflows/aurora-complete-rc.yml").read_text()
        self.assertEqual(workflow.count("github.head_ref == 'design/aurora-glass-installed-acceptance'"), 2)
        self.assertIn("github.base_ref == 'integration/aurora-professional-candidate'", workflow)


    def test_date_menu_glass_runs_in_the_same_clean_compositor_session(self):
        script = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        workflow = (ROOT / ".github/workflows/gnome-visual-smoke.yml").read_text()
        self.assertIn('if [[ "${LOCALZET_TEST_DATE_MENU:-0}" == "1" ]]', script)
        self.assertIn('aurora-date-menu.png', script)
        self.assertIn('xdotool key --clearmodifiers Escape', script)
        self.assertIn('LOCALZET_TEST_DATE_MENU: "1"', workflow)
        self.assertNotIn('LOCALZET_GLASS_MENU_ONLY', workflow)
        self.assertNotIn('localzet-glass-menu-home', workflow)
        self.assertNotIn('out/gnome-glass-menu/', workflow)

    def test_installed_glass_uses_effect_backdrop_geometry_for_optical_crop(self):
        glass = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        self.assertIn("const bounds = [x, y, width, height].map(Math.round).join(',');", glass)
        self.assertIn("' bounds=' + bounds", glass)
        self.assertIn("Localzet Glass: wallpaper compositor effect active launcher .* bounds=", qemu)
        self.assertIn("bounds=\\([0-9,]*\\).*/\\1/p", qemu)
        self.assertNotIn("bounds=\\\\([0-9,]*\\\\)", qemu)
        self.assertNotIn("Localzet Launcher: bounds=", qemu)

    def test_installed_glass_qmp_click_uses_the_measured_launcher_button(self):
        qemu = (ROOT / "scripts/qemu-interactive-install-smoke.py").read_text()
        guest = qemu[qemu.index("def installed_script("):]
        button = guest.index('LOCALZET_CANDIDATE_GLASS_BUTTON')
        baseline = guest.index('LOCALZET_CANDIDATE_GLASS_BASE_READY')
        self.assertLess(button, baseline)
        self.assertIn('button_lines = [line for line in lines', qemu)
        self.assertIn('self.click(round((bx + bw / 2) / (width - 1) * 32767)', qemu)
        self.assertNotIn('round(124 / (width - 1)', qemu)
        self.assertIn('LOCALZET_CANDIDATE_GLASS_CAPTURE_READY', qemu)
        self.assertIn('Localzet Glass: wallpaper compositor effect active launcher mode=1', qemu)


    def test_visible_window_disables_dock_glass_before_tray_and_accessibility_fallback(self):
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        network = smoke.index('grep -F "Localzet Quick Actions: opened com.localzet.Network.desktop"')
        opaque = smoke.index('grep -F "Localzet Dock: material=opaque"', network)
        tray = smoke.index('check-nectarlink-tray.py', opaque)
        self.assertLess(network, opaque)
        self.assertLess(opaque, tray)
        self.assertIn("Localzet Dock: material=opaque", dock)
        self.assertNotIn('Localzet Launcher: activated org.gnome.Nautilus.desktop', smoke)


    def test_reduced_motion_disables_and_restores_compositor_glass(self):
        wallpaper = (ROOT / "extensions/localzet-shell@localzet.com/wallpaper-glass.js").read_text()
        dock = (ROOT / "extensions/localzet-shell@localzet.com/dock.js").read_text()
        panel = (ROOT / "extensions/localzet-shell@localzet.com/panel.js").read_text()
        smoke = (ROOT / "scripts/ci/gnome50-visual-smoke.sh").read_text()
        self.assertIn("return 'animations-disabled';", wallpaper)
        self.assertIn("changed::enable-animations", wallpaper)
        self.assertIn("changed::enable-animations", dock)
        self.assertIn("changed::enable-animations", panel)
        self.assertIn("panel opaque fallback reason=' + reason", panel)
        self.assertIn("console.log('Localzet Glass: opaque fallback ' + this._surface + ' reason=' + reason)", wallpaper)
        self.assertIn("enable-animations false", smoke)
        self.assertIn("enable-animations true", smoke)
        self.assertIn("launcher_glass_after > launcher_glass_before", smoke)
        self.assertIn("PASS: reduced-motion disables and restores panel, dock and launcher", smoke)

if __name__ == "__main__":
    unittest.main()
