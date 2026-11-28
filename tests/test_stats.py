import time
import pytest
from core.stats import PetStats


def test_stats_initialization():
    stats = PetStats()
    assert stats.happiness == 85.0
    assert stats.energy == 100.0
    assert stats.focus_active is False
    assert stats.focus_phase == "WORK"


def test_focus_timer_dynamic_break_message():
    stats = PetStats()
    # Configure custom 10-minute break
    stats.start_focus(work_mins=25, break_mins=10)
    assert stats.focus_active is True
    assert stats.focus_phase == "WORK"
    assert stats.work_duration_seconds == 1500
    assert stats.break_duration_seconds == 600

    # Fast-forward to end of work block
    stats.focus_seconds_remaining = 1
    msg = stats.tick_second()
    assert stats.focus_phase == "BREAK"
    assert "Time for a 10-minute break! ☕" in msg
    assert stats.focus_seconds_remaining == 600

    # Fast-forward to end of break block
    stats.focus_seconds_remaining = 1
    msg_break_over = stats.tick_second()
    assert stats.focus_phase == "WORK"
    assert "Break is over! Ready for another focus session?" in msg_break_over
    assert stats.focus_seconds_remaining == 1500


def test_focus_stop_resets_timer():
    stats = PetStats()
    stats.start_focus(work_mins=25, break_mins=5)
    assert stats.focus_active is True
    assert stats.focus_seconds_remaining == 1500

    stats.stop_focus()
    assert stats.focus_active is False
    assert stats.focus_seconds_remaining == 0
    assert stats.focus_phase == "WORK"


def test_user_idle_detection_and_activity():
    stats = PetStats()
    stats.idle_sleep_seconds = 5

    # Simulate past activity
    stats.last_user_activity = time.time() - 10
    assert stats.is_user_idle() is True

    # User activity resets timer
    stats.record_activity()
    assert stats.is_user_idle() is False


def test_natural_decay_and_interaction():
    stats = PetStats()
    stats.happiness = 50.0
    stats.curiosity = 40.0

    stats.pet_interaction()
    assert stats.happiness == 65.0
    assert stats.curiosity == 60.0

    stats.drain_energy(20.0)
    assert stats.energy == 80.0

    stats.recover_energy(10.0)
    assert stats.energy == 90.0
