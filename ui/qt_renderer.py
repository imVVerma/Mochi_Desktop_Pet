"""
PySide6 Anti-Aliased Per-Pixel Alpha Full-Feature Prototype for Mochi Desktop Pet.

Wires ConfigManager, PhysicsEngine, PetStats, PetFSM, DisplayMetrics, and SpeechBubble
into a translucent, frameless, anti-aliased Qt window so all features (cursor tracking,
hop-walk gait, corner loafing, micro-behaviours, accessories, Focus mode, mood tinting,
particles, speech bubbles, and context menu) can be tested in Qt before replacing Tkinter.

Run standalone:
    python -m ui.qt_renderer
"""
import ctypes
import logging
import math
import random
import signal
import sys
import threading
from typing import Dict, List, Optional

from core.config import ConfigManager
from core.fsm import PetFSM, State
from core.hotkeys import GlobalHotkeyManager
from core.pal.display import DisplayMetrics
from core.physics import (
    Bounds,
    PhysicsEngine,
    get_primary_taskbar_height,
    get_virtual_screen_bounds,
)
from core.stats import PetStats
from ui.bubble import SpeechBubble
from ui.canvas_renderer import (
    BELLY_COLOR,
    BLUSH_COLOR,
    INNER_EAR_COLOR,
    MOOD_TINTS,
    NOSE_COLOR,
    OUTLINE_COLOR,
    PUPIL_COLOR,
    blend_hex_color,
)
from ui.tray import TrayManager

logger = logging.getLogger("DesktopPet.Qt")

try:
    from PySide6.QtCore import QObject, QPointF, QRectF, QTimer, Qt, Signal
    from PySide6.QtGui import (
        QAction,
        QBrush,
        QColor,
        QCursor,
        QFont,
        QPainter,
        QPainterPath,
        QPen,
        QPolygonF,
    )
    from PySide6.QtWidgets import QApplication, QMenu, QWidget

    PYSIDE6_AVAILABLE = True
except ImportError:
    PYSIDE6_AVAILABLE = False


def get_qt_mood_color(
    base_color: str,
    state: State,
    auto_color: bool = False,
    color_hue: float = 0.5,
) -> str:
    """Computes body color: keeps base_color dominant with <=15% mood tinting."""
    if auto_color:
        r = int(220 + 30 * math.sin(color_hue))
        g = int(210 + 35 * math.sin(color_hue + 2.094))
        b = int(230 + 25 * math.cos(color_hue))
        base = f"#{r:02x}{g:02x}{b:02x}"
    else:
        base = base_color

    tint = MOOD_TINTS.get(state)
    if not tint:
        return base
    tint_hex, alpha = tint
    return blend_hex_color(base, tint_hex, min(0.15, alpha))


if PYSIDE6_AVAILABLE:

    def _get_qt_bounds_and_taskbar():
        """Returns (Bounds, taskbar_height) in Qt logical (device-independent) pixels."""
        screens = QApplication.screens()
        primary = QApplication.primaryScreen()
        if not screens or not primary:
            b = get_virtual_screen_bounds()
            return b, get_primary_taskbar_height(b.max_y)

        min_x = min(s.geometry().left() for s in screens)
        min_y = min(s.geometry().top() for s in screens)
        max_x = max(s.geometry().right() + 1 for s in screens)
        max_y = max(s.geometry().bottom() + 1 for s in screens)

        p_geom = primary.geometry()
        p_avail = primary.availableGeometry()
        p_right = p_geom.right() + 1
        p_bottom = p_geom.bottom() + 1
        taskbar_h = max(0, p_bottom - (p_avail.bottom() + 1)) or 45
        return Bounds(min_x, min_y, max_x, max_y, p_right, p_bottom), taskbar_h

    class _QtBridge(QObject):
        """Thread-safe signal bridge for dispatching tray/hotkey/IPC callbacks onto Qt's main thread."""

        dispatch = Signal(object)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.dispatch.connect(lambda fn: fn())

    class QtMochiWindow(QWidget):
        """Full-featured PySide6 window for Mochi with per-pixel alpha, hotkeys, tray, and preferences."""

        def __init__(self, config_path: str = "config.json", toggle_event=None):
            super().__init__()
            self.config_manager = ConfigManager(config_path)
            self.toggle_event = toggle_event
            self.is_running = True
            self.is_visible = True
            self._bridge = _QtBridge(self)

            scale = float(self.config_manager.get("scale", 1.0))
            self.pet_width = max(70, int(140 * scale))
            self.pet_height = max(70, int(140 * scale))

            bounds, taskbar_h = _get_qt_bounds_and_taskbar()
            self.physics = PhysicsEngine(
                width=self.pet_width,
                height=self.pet_height,
                bounds=bounds,
                taskbar_height=taskbar_h,
                home_corner=self.config_manager.get("home_corner", "bottom_right"),
            )

            circ_cfg = self.config_manager.get("circadian", {})
            self.stats = PetStats(
                bedtime_hour=circ_cfg.get("bedtime_hour", 23),
                wake_hour=circ_cfg.get("wake_hour", 7),
                idle_sleep_seconds=circ_cfg.get("idle_sleep_seconds", 180),
                idle_dock_seconds=circ_cfg.get("idle_dock_seconds", 15),
            )

            wellness_cfg = self.config_manager.get("wellness_reminders", {})
            self.stats.reminders_enabled = wellness_cfg.get("enabled", True)
            self.stats.reminder_interval_seconds = wellness_cfg.get("interval_minutes", 20) * 60
            if "messages" in wellness_cfg:
                self.stats.reminder_messages = wellness_cfg["messages"]

            self.fsm = PetFSM(self.stats, self.physics)
            self.fsm.walk_speed = float(self.config_manager.get("walk_speed", 3.0))

            # Visual animation state
            self.color_hue: float = 0.5
            self.anim_tick: int = 0
            self.blink_timer: int = 0
            self.is_blinking: bool = False
            self.ear_flop_l: float = -14.0
            self.ear_flop_r: float = 14.0
            self.loaf_factor: float = 0.0
            self.head_tilt_x: float = 0.0
            self.mouse_rel_x: float = 0.0
            self.mouse_rel_y: float = 0.0
            self.last_pointer_pos = (0, 0)
            self.particles: List[Dict] = []
            self.speech_bubble = SpeechBubble()
            self._grab_offset_x: float = self.pet_width / 2.0
            self._grab_offset_y: float = self.pet_height / 2.0

            self.setWindowFlags(
                Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            )
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.resize(self.pet_width, self.pet_height)
            self.move(int(self.physics.x), int(self.physics.y))

            # ~20 FPS animation/physics timer (throttled when sleeping)
            self._anim_timer = QTimer(self)
            self._anim_timer.timeout.connect(self._on_tick)
            self._anim_timer.start(50)

            # 1-second wall-clock timer for Pomodoro, reminders, decay & hot-reload
            self._wall_timer = QTimer(self)
            self._wall_timer.timeout.connect(self._on_wall_clock)
            self._wall_timer.start(1000)

            # Global non-admin hotkeys
            self.hotkey_manager = GlobalHotkeyManager(
                hotkeys_config=self.config_manager.get("hotkeys", {}),
                on_toggle_visibility=lambda: self._dispatch_main(self.toggle_visibility),
                on_toggle_focus=lambda: self._dispatch_main(self.toggle_focus_mode),
                on_pet=lambda: self._dispatch_main(self.handle_pet),
            )
            self.hotkey_manager.start()

            # System Tray Manager
            self.tray = TrayManager(
                on_toggle_visibility=lambda: self._dispatch_main(self.toggle_visibility),
                on_toggle_focus=lambda: self._dispatch_main(self.toggle_focus_mode),
                on_toggle_sleep=lambda: self._dispatch_main(self.toggle_sleep),
                on_pet=lambda: self._dispatch_main(self.handle_pet),
                on_change_color=lambda c: self._dispatch_main(lambda col=c: self._set_base_color(col)),
                on_open_preferences=lambda: self._dispatch_main(self.open_preferences_dialog),
                on_exit=lambda: self._dispatch_main(self.exit_app),
            )
            self.tray.start()

            # Single-instance IPC toggle listener
            if self.toggle_event and sys.platform == "win32":
                def _toggle_listener():
                    kernel32 = ctypes.windll.kernel32
                    while self.is_running and self.toggle_event:
                        res = kernel32.WaitForSingleObject(self.toggle_event, 200)
                        if res == 0:
                            self._dispatch_main(self.toggle_visibility)

                self._toggle_thread = threading.Thread(target=_toggle_listener, daemon=True)
                self._toggle_thread.start()

            self.speech_bubble.show("Mochi is ready! ✨", duration_seconds=3.0)

        def _dispatch_main(self, fn) -> None:
            if self.is_running:
                self._bridge.dispatch.emit(fn)

        def toggle_visibility(self) -> None:
            if self.is_visible:
                self.hide()
                self.is_visible = False
                logger.info("Pet dismissed to tray / background.")
            else:
                self.show()
                self.raise_()
                self.is_visible = True
                logger.info("Pet summoned back to desktop.")

        def open_preferences_dialog(self) -> None:
            """Opens the Preferences & Wardrobe dialog using a lightweight modal Tk root."""
            try:
                import tkinter as tk
                from ui.settings_dialog import SettingsDialog

                tk_root = tk.Tk()
                tk_root.withdraw()

                def _on_save(new_cfg: dict) -> None:
                    self.apply_preferences(new_cfg)
                    try:
                        tk_root.quit()
                    except Exception:
                        pass

                dlg = SettingsDialog(
                    parent=tk_root,
                    config_data=self.config_manager.data,
                    on_save=_on_save,
                )

                def _poll_close():
                    try:
                        if not dlg.window.winfo_exists():
                            tk_root.quit()
                            return
                    except Exception:
                        tk_root.quit()
                        return
                    tk_root.after(150, _poll_close)

                tk_root.after(150, _poll_close)
                tk_root.mainloop()
                try:
                    tk_root.destroy()
                except Exception:
                    pass
            except Exception as e:
                logger.error("Failed opening preferences dialog: %s", e)

        def apply_preferences(self, new_config: dict) -> None:
            """Applies newly saved preferences from SettingsDialog."""
            self.config_manager.data = new_config
            self.config_manager.save()

            hotkeys = new_config.get("hotkeys", {})
            if hasattr(self, "hotkey_manager") and self.hotkey_manager:
                self.hotkey_manager.update_hotkeys(hotkeys)

            new_scale = float(new_config.get("scale", 1.0))
            new_w = max(70, int(140 * new_scale))
            new_h = max(70, int(140 * new_scale))
            if new_w != self.pet_width or new_h != self.pet_height:
                self.pet_width = new_w
                self.pet_height = new_h
                self.physics.width = new_w
                self.physics.height = new_h
                self.resize(new_w, new_h)
                self.physics.clamp_position()
                self.move(int(self.physics.x), int(self.physics.y))

            new_color = new_config.get("base_color", "#FFB6C1")
            if hasattr(self, "tray") and self.tray:
                self.tray.update_icon_color(new_color)

            circ = new_config.get("circadian", {})
            self.stats.bedtime_hour = circ.get("bedtime_hour", 23)
            self.stats.wake_hour = circ.get("wake_hour", 7)
            self.stats.idle_dock_seconds = circ.get("idle_dock_seconds", 15)
            self.stats.idle_sleep_seconds = circ.get("idle_sleep_seconds", 180)

            wellness = new_config.get("wellness_reminders", {})
            self.stats.reminders_enabled = wellness.get("enabled", True)
            self.stats.reminder_interval_seconds = wellness.get("interval_minutes", 20) * 60

            self.speech_bubble.show("Preferences updated! ✨", duration_seconds=3.0)
            self.spawn_particle("✨", new_color, size=14)

        def exit_app(self) -> None:
            if not self.is_running:
                return
            self.is_running = False
            try:
                self._anim_timer.stop()
                self._wall_timer.stop()
            except Exception:
                pass
            if hasattr(self, "hotkey_manager") and self.hotkey_manager:
                self.hotkey_manager.stop()
            if hasattr(self, "tray") and self.tray:
                self.tray.stop()
            app = QApplication.instance()
            if app:
                app.quit()

        def spawn_particle(self, text: str, color: str, size: int = 12, lifetime: int = 24) -> None:
            s = min(self.pet_width / 140.0, self.pet_height / 140.0)
            self.particles.append({
                "x": self.pet_width / 2.0 + random.uniform(-20.0 * s, 20.0 * s),
                "y": max(8.0, self.pet_height * 0.35),
                "vx": random.uniform(-0.5 * s, 0.5 * s),
                "vy": random.uniform(-1.5 * s, -0.8 * s),
                "text": text,
                "color": color,
                "size": max(7, int(size * s)),
                "life": lifetime,
            })

        def _on_tick(self) -> None:
            if not self.is_visible:
                if self._anim_timer.interval() != 200:
                    self._anim_timer.setInterval(200)
                return

            is_sleeping = (self.fsm.state == State.SLEEPING)
            target_interval = 250 if is_sleeping else 50
            if self._anim_timer.interval() != target_interval:
                self._anim_timer.setInterval(target_interval)

            # Global cursor tracking
            cursor = QCursor.pos()
            mx, my = cursor.x(), cursor.y()

            sys_idle = DisplayMetrics.get_system_idle_seconds()
            if sys_idle is not None:
                if sys_idle < 1.0:
                    self.stats.record_activity()
            elif (mx, my) != self.last_pointer_pos:
                self.stats.record_activity()
            self.last_pointer_pos = (mx, my)

            center_x = self.physics.x + self.pet_width / 2.0
            center_y = self.physics.y + self.pet_height / 2.0
            self.mouse_rel_x = mx - center_x
            self.mouse_rel_y = my - center_y
            dist = math.hypot(self.mouse_rel_x, self.mouse_rel_y)

            hover_radius = 55.0 * (self.pet_width / 140.0)
            if dist < hover_radius:
                self.stats.record_interaction()

            self.fsm.on_mouse_proximity(dist)
            self.physics.tick()
            self.fsm.tick()

            self.move(int(self.physics.x), int(self.physics.y))

            if is_sleeping and self.fsm.state_ticks % 60 == 0:
                self.spawn_particle("z", "#7E57C2", size=10)
            if self.fsm.state == State.DANCING and self.fsm.state_ticks % 25 == 0:
                self.spawn_particle("♥", "#FF4081", size=12)

            self.anim_tick += 1
            self.color_hue += 0.015
            for p in self.particles[:]:
                p["x"] += p["vx"]
                p["y"] += p["vy"]
                p["life"] -= 1
                if p["life"] <= 0:
                    self.particles.remove(p)
            self.speech_bubble.tick()

            # Blinking
            self.blink_timer += 1
            if self.blink_timer > 85 and not self.is_blinking:
                if random.random() < 0.09:
                    self.is_blinking = True
                    self.blink_timer = 0
            elif self.is_blinking and self.blink_timer > 3:
                self.is_blinking = False
                self.blink_timer = 0

            self.update()

        def _on_wall_clock(self) -> None:
            self.config_manager.check_hot_reload()
            msg = self.stats.tick_second()
            if msg:
                self.speech_bubble.show(msg, duration_seconds=6.0)
            self.stats.natural_decay()

        def mousePressEvent(self, event) -> None:
            if event.button() == Qt.LeftButton:
                gpos = event.globalPosition()
                self._grab_offset_x = gpos.x() - self.physics.x
                self._grab_offset_y = gpos.y() - self.physics.y
                self.stats.record_interaction()
                self.physics.start_drag(gpos.x(), gpos.y())
                self.fsm.on_mouse_press()
                event.accept()

        def mouseMoveEvent(self, event) -> None:
            if event.buttons() & Qt.LeftButton:
                gpos = event.globalPosition()
                self.stats.record_interaction()
                self.physics.update_drag(
                    gpos.x(), gpos.y(), self._grab_offset_x, self._grab_offset_y
                )
                self.move(int(self.physics.x), int(self.physics.y))
                event.accept()

        def mouseReleaseEvent(self, event) -> None:
            if event.button() == Qt.LeftButton:
                self.stats.record_interaction()
                vx, vy = self.physics.release_drag()
                self.fsm.on_mouse_release(vx, vy)
                event.accept()

        def mouseDoubleClickEvent(self, event) -> None:
            if event.button() == Qt.LeftButton:
                self.handle_pet()
                event.accept()

        def handle_pet(self) -> None:
            self.stats.record_interaction()
            self.fsm.on_petting()
            self.spawn_particle("♥", "#FF4081", size=14)
            quotes = ["I love you! ✨", "Hehe, that tickles! 🌸", "Best friends! 💖", "Yay! 🎉"]
            self.speech_bubble.show(random.choice(quotes), duration_seconds=3.0)

        def toggle_focus_mode(self) -> None:
            self.stats.record_activity()
            if self.stats.focus_active:
                self.stats.stop_focus()
                self.fsm.transition_to(State.IDLE)
                self.speech_bubble.show("Focus session stopped! 😊", duration_seconds=3.0)
            else:
                focus_cfg = self.config_manager.get("focus_mode", {})
                work_mins = focus_cfg.get("work_duration_minutes", 25)
                break_mins = focus_cfg.get("break_duration_minutes", 5)
                self.stats.start_focus(work_mins=work_mins, break_mins=break_mins)
                self.fsm.transition_to(State.FOCUS)
                self.speech_bubble.show(
                    f"Focus Mode: {work_mins}m sprint! Let's do this! 🎓",
                    duration_seconds=4.0,
                )

        def toggle_sleep(self) -> None:
            self.stats.record_activity()
            if self.fsm.state == State.SLEEPING:
                self.fsm.transition_to(State.STRETCH)
                self.spawn_particle("!", "#FFB74D", size=14)
                self.speech_bubble.show("Good morning! ☀️", duration_seconds=3.0)
            else:
                self.fsm.transition_to(State.YAWN)
                self.spawn_particle("z", "#7E57C2", size=12)
                self.speech_bubble.show("Sweet dreams... 🌙", duration_seconds=3.0)

        def contextMenuEvent(self, event) -> None:
            menu = QMenu(self)
            pet_name = self.config_manager.get("pet_name", "Mochi")
            header = menu.addAction(f"🐾 {pet_name} (Qt Preview)")
            header.setEnabled(False)
            menu.addSeparator()

            act_pet = menu.addAction("💖 Pet Mochi")
            act_pet.triggered.connect(self.handle_pet)

            focus_label = "⏹ Stop Focus" if self.stats.focus_active else "🎓 Start Focus Mode"
            act_focus = menu.addAction(focus_label)
            act_focus.triggered.connect(self.toggle_focus_mode)

            sleep_label = "☀️ Wake Up" if self.fsm.state == State.SLEEPING else "🌙 Sleep"
            act_sleep = menu.addAction(sleep_label)
            act_sleep.triggered.connect(self.toggle_sleep)

            # Accessories submenu
            acc_menu = menu.addMenu("🎀 Accessories")
            for acc in ["None", "Ribbon", "Crown", "Sakura", "Glasses", "Top Hat", "Scarf"]:
                a = acc_menu.addAction(acc)
                a.triggered.connect(lambda _=False, name=acc: self._set_accessory(name))

            # Colors submenu
            col_menu = menu.addMenu("🎨 Fur Color")
            auto_act = col_menu.addAction("🌈 Auto Pastel Cycle")
            auto_act.triggered.connect(lambda: self._set_auto_color(True))
            for label, hex_val in [
                ("🌸 Blossom Pink", "#FFB6C1"),
                ("🍮 Cream Puff", "#FFF3B0"),
                ("☁️ Sky Blue", "#B5EAD7"),
                ("💜 Lavender", "#E2D1F9"),
                ("🍑 Warm Peach", "#FFDAB9"),
            ]:
                c = col_menu.addAction(label)
                c.triggered.connect(lambda _=False, h=hex_val: self._set_base_color(h))

            # Test Micro-Behaviours submenu
            test_menu = menu.addMenu("🧪 Test Behaviours")
            for label, st in [
                ("🥱 Yawn → Sleep", State.YAWN),
                ("🙆 Stretch", State.STRETCH),
                ("👂 Ear Scratch", State.EAR_SCRATCH),
                ("👃 Sniff & Nibble", State.SNIFF_NIBBLE),
                ("💃 Dance", State.DANCING),
                ("🐇 Hop Wander", State.WANDERING),
                ("🦘 Jump", State.JUMPING),
            ]:
                t_act = test_menu.addAction(label)
                t_act.triggered.connect(lambda _=False, s=st: self.fsm.transition_to(s))

            menu.addSeparator()
            act_prefs = menu.addAction("⚙️ Preferences & Wardrobe...")
            act_prefs.triggered.connect(self.open_preferences_dialog)
            act_hide = menu.addAction("👁️ Dismiss to Tray (Alt+Q)")
            act_hide.triggered.connect(self.toggle_visibility)
            act_exit = menu.addAction("🚪 Quit Mochi")
            act_exit.triggered.connect(self.exit_app)
            menu.exec(event.globalPos())

        def _set_accessory(self, name: str) -> None:
            self.config_manager.set("accessory", name, auto_save=True)
            self.spawn_particle("✨", "#FFD700", size=14)

        def _set_auto_color(self, enabled: bool) -> None:
            self.config_manager.set("auto_color", enabled, auto_save=True)

        def _set_base_color(self, hex_val: str) -> None:
            self.config_manager.set("base_color", hex_val, auto_save=True)
            self.config_manager.set("auto_color", False, auto_save=True)
            if hasattr(self, "tray") and self.tray:
                self.tray.update_icon_color(hex_val)
            self.spawn_particle("✦", hex_val, size=14)

        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

            state = self.fsm.state
            offset_y, stretch_x = self.physics.get_visual_deformations()
            vel_speed = math.hypot(self.physics.vx, self.physics.vy)
            is_docked = self.physics.is_near_home(threshold=30.0)
            auto_color = self.config_manager.get("auto_color", True)
            base_color = self.config_manager.get("base_color", "#FFB6C1")
            accessory = self.config_manager.get("accessory", "None")

            s = max(0.4, min(self.pet_width / 140.0, self.pet_height / 140.0))
            is_sleeping = (state == State.SLEEPING)
            is_tired = (state == State.TIRED)
            is_moving = (state in [State.WANDERING, State.RETURNING_HOME])

            is_loafing = (is_docked and not is_moving and not is_sleeping and state != State.DRAGGED)
            target_loaf = 1.0 if is_loafing else 0.0
            self.loaf_factor += (target_loaf - self.loaf_factor) * 0.12

            breath_speed = 0.045 if is_sleeping else 0.085
            breath_amp = 1.8 if is_sleeping else 1.2
            breath_offset = math.sin(self.anim_tick * breath_speed) * breath_amp

            micro_stretch = -4.5 if state == State.STRETCH else 0.0
            micro_offset_y = (
                -2.0
                if state == State.STRETCH
                else (math.sin(self.anim_tick * 0.9) * 1.2 if state == State.SNIFF_NIBBLE else 0.0)
            )

            cx = self.pet_width / 2.0
            cy = self.pet_height / 2.0 + (
                offset_y + micro_offset_y + 11.0 - (breath_offset * 0.5) + (self.loaf_factor * 2.5)
            ) * s
            rx = max(22.0 * s, (39.0 + stretch_x + micro_stretch - (breath_offset * 0.4) + (self.loaf_factor * 3.5)) * s)
            ry = max(20.0 * s, (37.0 - (stretch_x + micro_stretch) * 0.5 + breath_offset - (self.loaf_factor * 2.5)) * s)

            body_hex = get_qt_mood_color(base_color, state, auto_color=auto_color, color_hue=self.color_hue)
            body_color = QColor(body_hex)
            outline_color = QColor(OUTLINE_COLOR)
            outline_pen = QPen(outline_color, max(1.4, 2.0 * s), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

            # 1. Fluffy Tail (flips away from cursor)
            tail_dir = -1.0 if self.mouse_rel_x >= 0 else 1.0
            tail_wag = math.sin(self.anim_tick * 0.28) * ((2.5 if not is_sleeping else 0.5) * s)
            tail_cx = cx + tail_dir * (rx * 0.82)
            tail_cy = cy + ry * 0.32 + tail_wag
            tail_r = 11.5 * s
            painter.setPen(outline_pen)
            painter.setBrush(QBrush(QColor("#FFFFFF")))
            painter.drawEllipse(QPointF(tail_cx, tail_cy), tail_r, tail_r)

            # 2. Floppy Ears
            if is_sleeping or is_tired or state == State.YAWN:
                target_flop_l, target_flop_r = -55.0, 55.0
            elif state == State.EAR_SCRATCH:
                target_flop_l = -42.0 + math.sin(self.anim_tick * 0.9) * 8.0
                target_flop_r = 12.0
            elif state in [State.EXCITED, State.DANCING, State.STRETCH]:
                target_flop_l = -5.0 + math.sin(self.anim_tick * 0.5) * 6.0
                target_flop_r = 5.0 - math.sin(self.anim_tick * 0.5) * 6.0
            elif state == State.FALLING or vel_speed > 6.0:
                target_flop_l, target_flop_r = -35.0, 35.0
            else:
                ear_sway = math.sin(self.anim_tick * 0.12) * 3.5 + math.sin(self.anim_tick * 0.24) * 1.0
                loaf_ear_drape = self.loaf_factor * 15.0
                target_flop_l = -15.0 - loaf_ear_drape + ear_sway
                target_flop_r = 15.0 + loaf_ear_drape - ear_sway

            self.ear_flop_l += (target_flop_l - self.ear_flop_l) * 0.25
            self.ear_flop_r += (target_flop_r - self.ear_flop_r) * 0.25
            ear_head_y = cy - ry * 0.72
            self._draw_ear(painter, cx - 14.5 * s, ear_head_y, self.ear_flop_l, -1.0, s, body_color, outline_pen)
            self._draw_ear(painter, cx + 14.5 * s, ear_head_y, self.ear_flop_r, 1.0, s, body_color, outline_pen)

            # 3. Chubby Body
            painter.setPen(outline_pen)
            painter.setBrush(QBrush(body_color))
            painter.drawEllipse(QPointF(cx, cy), rx, ry)

            # 4. Creamy Belly Patch
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(BELLY_COLOR)))
            painter.drawEllipse(QPointF(cx, cy + ry * 0.28), rx * 0.54, ry * 0.52)

            # 5. Paws / Feet
            if not is_sleeping:
                step_phase = math.sin(self.anim_tick * 0.45) * (3.5 * s) if is_moving else 0.0
                left_foot_y = cy + ry - 4.0 * s + step_phase
                right_foot_y = cy + ry - 4.0 * s - step_phase
                foot_w = max(6.0 * s, (12.0 - self.loaf_factor * 3.5) * s)
                foot_h = max(4.0 * s, (7.5 - self.loaf_factor * 2.5) * s)
                foot_spacing = (22.0 - self.loaf_factor * 9.0) * s
                painter.setPen(outline_pen)
                painter.setBrush(QBrush(body_color))
                painter.drawEllipse(QPointF(cx - foot_spacing, left_foot_y), foot_w, foot_h)
                painter.drawEllipse(QPointF(cx + foot_spacing, right_foot_y), foot_w, foot_h)

            # 6. Cursor Curiosity & Head Tilt
            dist = math.hypot(self.mouse_rel_x, self.mouse_rel_y) or 1.0
            target_tilt = (
                (self.mouse_rel_x / dist) * min(3.0 * s, dist * 0.035 * s)
                if (not is_sleeping and dist < 180.0 * s)
                else 0.0
            )
            self.head_tilt_x += (target_tilt - self.head_tilt_x) * 0.15
            face_cx = cx + self.head_tilt_x

            # 7. Rosy Cheek Blush
            if not is_sleeping:
                blush_rx = (8.0 + breath_offset * 0.3) * s
                blush_ry = 4.5 * s
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(BLUSH_COLOR)))
                painter.drawEllipse(QPointF(face_cx - rx * 0.68, cy + 3.0 * s), blush_rx, blush_ry)
                painter.drawEllipse(QPointF(face_cx + rx * 0.68, cy + 3.0 * s), blush_rx, blush_ry)

            # 8. Whiskers
            whisker_speed = 1.0 if state == State.SNIFF_NIBBLE else 0.3
            whisker_amp = 2.8 if state == State.SNIFF_NIBBLE else 1.5
            whisker_wiggle = math.sin(self.anim_tick * whisker_speed) * (whisker_amp * s) if not is_sleeping else 0.0
            painter.setPen(QPen(outline_color, max(1.1, 1.4 * s), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(face_cx - 18.0 * s, cy + 3.0 * s), QPointF(face_cx - 34.0 * s, cy + 1.0 * s + whisker_wiggle))
            painter.drawLine(QPointF(face_cx - 18.0 * s, cy + 6.5 * s), QPointF(face_cx - 32.0 * s, cy + 8.5 * s - whisker_wiggle))
            painter.drawLine(QPointF(face_cx + 18.0 * s, cy + 3.0 * s), QPointF(face_cx + 34.0 * s, cy + 1.0 * s + whisker_wiggle))
            painter.drawLine(QPointF(face_cx + 18.0 * s, cy + 6.5 * s), QPointF(face_cx + 32.0 * s, cy + 8.5 * s - whisker_wiggle))

            # 9. Pupil Tracking & Anime Eyes
            pupil_max = 4.0 * s
            pupil_x = (self.mouse_rel_x / dist) * min(pupil_max, dist * 0.07 * s)
            pupil_y = (self.mouse_rel_y / dist) * min(pupil_max, dist * 0.07 * s)
            eye_lx = face_cx - 13.0 * s
            eye_rx = face_cx + 13.0 * s
            eye_y = cy - 6.5 * s

            if is_sleeping:
                painter.setPen(outline_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawArc(QRectF(eye_lx - 7.5 * s, eye_y - 4.0 * s, 15.0 * s, 11.5 * s), 180 * 16, 180 * 16)
                painter.drawArc(QRectF(eye_rx - 7.5 * s, eye_y - 4.0 * s, 15.0 * s, 11.5 * s), 180 * 16, 180 * 16)
            elif self.is_blinking:
                painter.setPen(outline_pen)
                painter.drawLine(QPointF(eye_lx - 7.5 * s, eye_y + 1.0 * s), QPointF(eye_lx + 7.5 * s, eye_y + 1.0 * s))
                painter.drawLine(QPointF(eye_rx - 7.5 * s, eye_y + 1.0 * s), QPointF(eye_rx + 7.5 * s, eye_y + 1.0 * s))
            elif state in [State.DANCING, State.STRETCH]:
                painter.setPen(QPen(outline_color, max(1.8, 2.5 * s), Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(eye_lx - 7.5 * s, eye_y - 4.5 * s), QPointF(eye_lx, eye_y))
                painter.drawLine(QPointF(eye_lx - 7.5 * s, eye_y + 4.5 * s), QPointF(eye_lx, eye_y))
                painter.drawLine(QPointF(eye_rx, eye_y), QPointF(eye_rx + 7.5 * s, eye_y - 4.5 * s))
                painter.drawLine(QPointF(eye_rx, eye_y), QPointF(eye_rx + 7.5 * s, eye_y + 4.5 * s))
            elif state == State.YAWN:
                painter.setPen(outline_pen)
                painter.drawLine(QPointF(eye_lx - 7.5 * s, eye_y), QPointF(eye_lx + 7.5 * s, eye_y + 1.5 * s))
                painter.drawLine(QPointF(eye_rx - 7.5 * s, eye_y + 1.5 * s), QPointF(eye_rx + 7.5 * s, eye_y))
            elif state == State.FOCUS:
                glass_r = 8.5 * s
                painter.setPen(outline_pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(eye_lx, eye_y), glass_r, glass_r)
                painter.drawEllipse(QPointF(eye_rx, eye_y), glass_r, glass_r)
                painter.drawLine(QPointF(eye_lx + glass_r, eye_y), QPointF(eye_rx - glass_r, eye_y))
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(QColor(PUPIL_COLOR)))
                painter.drawEllipse(QPointF(eye_lx, eye_y), 2.8 * s, 2.8 * s)
                painter.drawEllipse(QPointF(eye_rx, eye_y), 2.8 * s, 2.8 * s)
            elif vel_speed > 8.0 or state == State.FALLING:
                for ex in (eye_lx, eye_rx):
                    painter.setPen(outline_pen)
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
                    painter.drawEllipse(QPointF(ex, eye_y), 7.5 * s, 7.5 * s)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(PUPIL_COLOR)))
                    painter.drawEllipse(QPointF(ex, eye_y), 3.8 * s, 3.8 * s)
            else:
                for ex in (eye_lx, eye_rx):
                    painter.setPen(outline_pen)
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
                    painter.drawEllipse(QPointF(ex, eye_y), 8.0 * s, 10.5 * s)
                    px, py = ex + pupil_x, eye_y + pupil_y
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(QColor(PUPIL_COLOR)))
                    painter.drawEllipse(QPointF(px, py), 5.0 * s, 6.0 * s)
                    painter.setBrush(QBrush(QColor("#FFFFFF")))
                    painter.drawEllipse(QPointF(px - 2.2 * s, py - 2.8 * s), 1.8 * s, 1.8 * s)
                    painter.drawEllipse(QPointF(px + 2.2 * s, py + 2.2 * s), 1.0 * s, 1.0 * s)

            # 10. Nose, Mouth & Scratching Paw
            nose_twitch = math.sin(self.anim_tick * 1.1) * (1.8 * s) if state == State.SNIFF_NIBBLE else 0.0
            nose_y = cy + 2.0 * s + nose_twitch
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(NOSE_COLOR)))
            painter.drawPolygon(QPolygonF([
                QPointF(face_cx - 3.2 * s, nose_y),
                QPointF(face_cx + 3.2 * s, nose_y),
                QPointF(face_cx, nose_y + 3.2 * s),
            ]))

            if state == State.YAWN:
                painter.setPen(outline_pen)
                painter.setBrush(QBrush(QColor("#FF85A1")))
                painter.drawEllipse(QPointF(face_cx, nose_y + 9.5 * s), 5.5 * s, 5.2 * s)
            elif state in [State.EXCITED, State.DANCING]:
                painter.setPen(outline_pen)
                painter.setBrush(QBrush(QColor("#FF6B6B")))
                painter.drawEllipse(QPointF(face_cx, nose_y + 8.2 * s), 4.5 * s, 3.8 * s)
            else:
                painter.setPen(QPen(outline_color, max(1.2, 1.4 * s), Qt.SolidLine, Qt.RoundCap))
                painter.setBrush(Qt.NoBrush)
                painter.drawLine(QPointF(face_cx, nose_y + 3.2 * s), QPointF(face_cx, nose_y + 6.0 * s))
                painter.drawArc(QRectF(face_cx - 7.5 * s, nose_y + 2.0 * s, 7.5 * s, 6.8 * s), 200 * 16, 140 * 16)
                painter.drawArc(QRectF(face_cx, nose_y + 2.0 * s, 7.5 * s, 6.8 * s), 200 * 16, 140 * 16)

            if state == State.EAR_SCRATCH:
                scratch_y = cy - ry * 0.45 + math.sin(self.anim_tick * 0.9) * (3.5 * s)
                scratch_x = cx - rx * 0.85
                painter.setPen(outline_pen)
                painter.setBrush(QBrush(body_color))
                painter.drawEllipse(QPointF(scratch_x, scratch_y), 6.0 * s, 5.0 * s)

            # 11. Accessories
            self._draw_accessory(painter, accessory, face_cx, cy, rx, ry, s, outline_pen)

            # 12. Floating Particles
            for p in self.particles:
                painter.setPen(QColor(p["color"]))
                painter.setFont(QFont("Segoe UI", p["size"], QFont.Bold))
                painter.drawText(QPointF(p["x"], p["y"]), p["text"])

            # 13. Anti-Aliased Speech Bubble
            if self.speech_bubble.is_active and self.speech_bubble.text:
                self._draw_speech_bubble(painter, cx, max(4.0, cy - ry - 20.0 * s), s)

        def _draw_speech_bubble(self, painter: "QPainter", pet_cx: float, pet_top_y: float, s: float) -> None:
            text = self.speech_bubble.text
            font = QFont("Segoe UI", max(7, int(8.5 * s)), QFont.DemiBold)
            painter.setFont(font)
            fm = painter.fontMetrics()
            max_w = int(self.pet_width - 14)
            text_rect = fm.boundingRect(QRectF(0, 0, max_w, 100).toRect(), Qt.TextWordWrap | Qt.AlignCenter, text)

            bw = min(self.pet_width - 8.0, max(65.0 * s, text_rect.width() + 14.0 * s))
            bh = max(20.0 * s, text_rect.height() + 10.0 * s)
            bx = max(4.0, min(self.pet_width - bw - 4.0, pet_cx - bw / 2.0))
            by = max(3.0, min(pet_top_y - bh - 4.0 * s, self.pet_height - bh - 3.0))

            rect = QRectF(bx, by, bw, bh)
            painter.setPen(QPen(QColor("#D0C4B8"), 1.2))
            painter.setBrush(QBrush(QColor(255, 252, 248, 242)))
            painter.drawRoundedRect(rect, 7.0 * s, 7.0 * s)
            painter.setPen(QColor("#2C3E50"))
            painter.drawText(rect, Qt.TextWordWrap | Qt.AlignCenter, text)

        def _draw_accessory(
            self,
            painter: "QPainter",
            accessory: str,
            cx: float,
            cy: float,
            rx: float,
            ry: float,
            s: float,
            outline_pen: "QPen",
        ) -> None:
            if not accessory or accessory in ("None", "🐾 Natural (None)", "🐾 Natural"):
                return
            acc_lower = accessory.lower()

            if "ribbon" in acc_lower or "bow" in acc_lower:
                rx_pos, ry_pos = cx - rx * 0.55, cy - ry * 0.75
                painter.setPen(outline_pen)
                painter.setBrush(QBrush(QColor("#FF6B81")))
                painter.drawEllipse(QRectF(rx_pos - 11.0 * s, ry_pos - 7.5 * s, 11.0 * s, 13.0 * s))
                painter.drawEllipse(QRectF(rx_pos, ry_pos - 7.5 * s, 11.0 * s, 13.0 * s))
                painter.setBrush(QBrush(QColor("#FF3366")))
                painter.drawEllipse(QPointF(rx_pos, ry_pos), 3.8 * s, 3.8 * s)
            elif "crown" in acc_lower:
                top_y = cy - ry - 3.5 * s
                crown_poly = QPolygonF([
                    QPointF(cx - 15.0 * s, top_y),
                    QPointF(cx - 18.0 * s, top_y - 16.0 * s),
                    QPointF(cx - 7.5 * s, top_y - 7.0 * s),
                    QPointF(cx, top_y - 20.0 * s),
                    QPointF(cx + 7.5 * s, top_y - 7.0 * s),
                    QPointF(cx + 18.0 * s, top_y - 16.0 * s),
                    QPointF(cx + 15.0 * s, top_y),
                ])
                painter.setPen(QPen(QColor("#B8860B"), max(1.2, 1.4 * s)))
                painter.setBrush(QBrush(QColor("#FFD700")))
                painter.drawPolygon(crown_poly)
                painter.setBrush(QBrush(QColor("#FF1744")))
                painter.drawEllipse(QPointF(cx, top_y - 6.2 * s), 2.8 * s, 2.8 * s)
            elif "sakura" in acc_lower or "flower" in acc_lower:
                fx, fy = cx - rx * 0.6, cy - ry * 0.65
                painter.setPen(QPen(QColor("#FF85A1"), 1.0))
                painter.setBrush(QBrush(QColor("#FFB7C5")))
                for angle in (0, 72, 144, 216, 288):
                    rad = math.radians(angle)
                    painter.drawEllipse(
                        QPointF(fx + math.cos(rad) * 6.5 * s, fy + math.sin(rad) * 6.5 * s),
                        5.5 * s,
                        5.5 * s,
                    )
                painter.setPen(QPen(QColor("#FFA000"), 1.0))
                painter.setBrush(QBrush(QColor("#FFE082")))
                painter.drawEllipse(QPointF(fx, fy), 3.0 * s, 3.0 * s)
            elif "glasses" in acc_lower:
                gr = 9.0 * s
                gl_x, gr_x, gy = cx - 16.5 * s, cx + 16.5 * s, cy - 2.0 * s
                painter.setPen(QPen(QColor("#2C3E50"), max(1.4, 1.8 * s)))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(gl_x, gy), gr, gr)
                painter.drawEllipse(QPointF(gr_x, gy), gr, gr)
                painter.drawLine(QPointF(gl_x + gr, gy), QPointF(gr_x - gr, gy))
            elif "hat" in acc_lower:
                hx, hy = cx + 3.5 * s, cy - ry - 2.0 * s
                painter.setPen(QPen(QColor("#1A1A1A"), max(1.2, 1.4 * s)))
                painter.setBrush(QBrush(QColor("#2B2B2B")))
                painter.drawEllipse(QPointF(hx, hy + 0.8 * s), 20.0 * s, 4.8 * s)
                painter.setBrush(QBrush(QColor("#383838")))
                painter.drawRect(QRectF(hx - 13.0 * s, hy - 21.0 * s, 26.0 * s, 21.0 * s))
                painter.setBrush(QBrush(QColor("#E74C3C")))
                painter.drawRect(QRectF(hx - 13.0 * s, hy - 6.5 * s, 26.0 * s, 6.5 * s))
            elif "scarf" in acc_lower:
                sy = cy + ry * 0.55
                painter.setPen(QPen(QColor("#E57373"), max(1.2, 1.4 * s)))
                painter.setBrush(QBrush(QColor("#FF9AA2")))
                painter.drawEllipse(QRectF(cx - 22.0 * s, sy - 5.5 * s, 44.0 * s, 14.5 * s))
                painter.drawRect(QRectF(cx + 7.5 * s, sy + 2.0 * s, 9.0 * s, 18.0 * s))

        def _draw_ear(
            self,
            painter: "QPainter",
            base_x: float,
            base_y: float,
            angle_deg: float,
            ear_sign: float,
            s: float,
            body_color: "QColor",
            outline_pen: "QPen",
        ) -> None:
            ear_len = 46.0 * s
            rad = math.radians(angle_deg)
            tip_x = base_x + math.sin(rad) * ear_len
            tip_y = base_y - math.cos(rad) * ear_len
            mid_rad = math.radians(angle_deg * 0.7)
            mid_x = base_x + math.sin(mid_rad) * (ear_len * 0.55) + (ear_sign * 8.0 * s)
            mid_y = base_y - math.cos(mid_rad) * (ear_len * 0.55)

            outer_path = QPainterPath()
            outer_path.moveTo(base_x - 6.0 * s, base_y)
            outer_path.quadTo(mid_x - 7.0 * s * ear_sign, mid_y, tip_x, tip_y)
            outer_path.quadTo(mid_x + 7.0 * s * ear_sign, mid_y, base_x + 6.0 * s, base_y)
            outer_path.closeSubpath()

            painter.setPen(outline_pen)
            painter.setBrush(QBrush(body_color))
            painter.drawPath(outer_path)

            inner_path = QPainterPath()
            inner_path.moveTo(base_x - 2.5 * s, base_y - 3.5 * s)
            inner_path.quadTo(
                mid_x - 3.5 * s * ear_sign,
                mid_y,
                tip_x * 0.92 + base_x * 0.08,
                tip_y * 0.92 + base_y * 0.08,
            )
            inner_path.quadTo(mid_x + 3.5 * s * ear_sign, mid_y, base_x + 2.5 * s, base_y - 3.5 * s)
            inner_path.closeSubpath()

            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(QColor(INNER_EAR_COLOR)))
            painter.drawPath(inner_path)


def main() -> int:
    if not PYSIDE6_AVAILABLE:
        print(
            "PySide6 is not installed in this environment.\n"
            "To launch the anti-aliased per-pixel alpha prototype, install it via:\n"
            "    pip install PySide6\n"
            "and re-run: python -m ui.qt_renderer"
        )
        return 1

    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    window = QtMochiWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
