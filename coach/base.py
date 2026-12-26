"""Constants, settings defaults, car notes and imports shared by every module."""
# Split from coach_rev4.6.py in rev 5.0: same values, one place.

import argparse

import hashlib

import os

import csv

import ctypes

import json

import math

import re

import statistics

import sys

import threading

import time

from collections import deque

from datetime import datetime

from pathlib import Path

try:
    import tyre_model                      # live tyre wear model, fitted on the .ibt wear reads
except Exception:                          # file missing: the coach runs without it
    tyre_model = None

REVISION = "6.0"

LAPTIME_WAIT_S = 3.0     # how long to wait for iRacing to post the lap time

MIN_SPEED_FOR_FPS = 5.0  # m/s; ignore FPS while sitting in the pit box

MAX_STEP_PCT = 0.05      # a bigger jump in lap position means a reset or tow

MAX_SPOKEN_DELTA = 3.0   # bigger than this is a spin or traffic; you already know

# Phase 2: what caused a loss, measured against the reference lap on file
CAUSE_BRAKE_M = 8.0      # braking this many meters earlier or later than the reference

CAUSE_BRAKE_MAX_M = 60.0 # a bigger gap than this means the two brake applications are not the same one

CAUSE_COAST_S = 0.3      # this much more time off both pedals than the reference

CAUSE_APEX_KPH = 4.0     # this much slower at the slowest point

CAUSE_RELEASE_KPH = 8.0  # braking off this much more speed than the reference before letting go

FIRST_HIT_S = 0.3         # the first part of a stop, where the pressure is judged

FIRST_HIT_DROP = 0.12     # this much less brake (pedal fraction) than the reference in it is a soft hit

WIDE_LOCK = 1.3           # exit steering this many times your usual at the same spot, on the throttle...

WIDE_THROTTLE = 0.7       # ...at this much throttle or more, is running wide under power (understeer)

WIDE_MIN_RAD = 0.3        # and only with at least this much lock (rad), so straights never count

WIDE_GAIN = 0.75          # ...and the car turning less per unit of lock than usual (yaw/steer): understeer

WIDE_LAPS = 3             # clean exits needed to know your usual steering

WIDE_RISK = 0.5           # 50% more lock than usual on the throttle, at a corner you have gone off at: warn

WIDE_CALL_LAPS = 4        # at most once every 4 laps per corner

RECOVERY_MATCH_M = 30.0  # a brake application this far from any on the reference lap is a second brake

DIP_DROP = 0.3           # throttle falling this much below its peak on the exit is a lift

DIP_MATCH_M = 40.0       # ... unless the reference lap lifts within this distance too

VAR_STD = 0.15           # exit throttle spread (pedal fraction) that counts as inconsistent

VAR_LAPS = 3             # clean exits needed before judging the spread

VAR_CALL_LAPS = 3        # at most one throttle-consistency call this often

VAR_CORNER_LAPS = 5      # and the same corner not again within this many laps

WET_REF_LAPS = 3         # clean laps before a wet reference is built

DAMP_WETNESS = 2         # iRacing TrackWetness: 1 dry, 2 mostly dry, 3 very lightly wet ... 7

DRY_LINES = 2            # line crossings at "dry" before damp mode ends

RELEASE_LEVEL = 0.5      # the brake counts as released when it drops below this

CAUSE_THROTTLE_M = 10.0  # back to full throttle this many meters later

SHORT_OFF_S = 0.3        # off the racing surface this long is a track-limits off (no incident needed)

LIMIT_LAPS = 5           # track-limits call: offs at one corner on this many of the last laps...

LIMIT_COUNT = 3          # ...at least this many

LIMIT_CALL_LAPS = 5      # and not again for that corner within this many laps

OFF_TRACK_S = 1.0        # off the racing surface this long counts as an off, even with no

STRAIGHT_LIFT_S = 1.0    # off the throttle this long on a straight: not pushing (cool-down, letting a car by)

SPLIT_ROOM_S = 3.0       # the longer entry/exit cue is only used when the straight after

# feedback level -> (speak corner cues, smallest difference, losses only, lap focus)
LEVELS = {1: (False, 9.9, True, False),
          2: (False, 9.9, True, True),
          3: (True, 0.3, True, True),
          4: (True, 0.1, True, True),
          5: (True, 0.1, False, True)}

LEVEL_NAMES = {1: "lap time only", 2: "lap focus and car ahead", 3: "focus and losses over 0.3",
               4: "focus and losses over 0.1", 5: "focus, losses and gains"}

FOCUS_MIN_S = 0.1        # a lap whose worst corner lost less than this gets no focus

DEFAULT_OVERLAY = {"panel": [4118, 1129, 187, 87]}

DEFAULT_SETTINGS = {"volume": 100, "level": 2, "lap_time": False, "cue_advance_s": 0.2,
                    "reference": "best", "fuel_margin_laps": 0.2,
                    "overlay": DEFAULT_OVERLAY}

DEFAULT_KEYS = {"3": "volume_up", "1": "volume_down", "2": "mute",
                "6": "level_up", "4": "level_down", "5": "status",
                "J": "repeat", "K": "reference", "L": "bb_check", "H": "lap_time",
                "G": "what_went_wrong", "F": "tyres", "D": "fuel"}

ONE_PRESS_ACTIONS = {"mute", "status", "repeat", "lap_time", "bb_check", "reference", "what_went_wrong",
                     "tyres", "fuel"}   # ignore key auto-repeat

# cars: built-in notes, merged with cars\<car>.json (the file wins). "abs"/"tc" None = detect live.
CAR_PROFILES = {
    "bmwm4gt3": {"name": "BMW M4 GT3 EVO", "class": "GT3", "abs": True, "tc": True},
    "fordmustanggt3": {"name": "Ford Mustang GT3", "class": "GT3", "abs": True, "tc": True,
                       "brake_bias": {"dry": {"min": 53.0, "max": 54.0}}},
    "formulair04": {"name": "FIA F4", "class": "Formula", "abs": False, "tc": False},
    "radicalsr10": {"name": "Radical SR10", "class": "Prototype", "abs": False, "tc": None,
                    # 2027 S1 car (suspension update): rears lock below 52, fronts above 55
                    "brake_bias": {"dry": {"usual": 53.5, "min": 52.0, "max": 55.0}}},
}

REF_STEER_MAX = 6.85     # rad: the BMW M4 GT3's steering lock, which the steering limits were tuned on

CAR = {"key": "unknown", "abs": True, "tc": None, "steer_scale": 1.0}   # the car in use, set at connect

LOCK_DECEL_DROP = 0.25   # no ABS: deceleration this far below the zone's peak with the pedal held...

LOCK_HOLD_S = 0.10       # ...for this long is a possible lock-up

# brake bias check
BB_MIN_ZONES = 12         # braking zones needed at the current bias before judging (about 3 laps)

BB_COUNTERSTEER_S = 0.15  # counter-steer in one zone that counts as the rear stepping out

BB_LOCK_S = 0.10          # lock time in one zone that counts as a lock-up

BB_SHARE = 0.20           # share of zones (and at least 2) that must show it; one-offs are ignored

BB_BALANCE_REAR = 0.20    # front-minus-rear slip, percentage points: above = rears working harder

BB_BALANCE_FRONT = -0.33  # below = fronts working harder (Fuji: about -0.05 at 49%, -0.40 at 52.5%)

VOICE_DIR = "voices"

WEAR_COLOURS = ((95.0, "#35d06a"), (90.0, "#c8d64a"), (85.0, "#ffb020"), (0.0, "#ff4d4d"))

WEAR_FILLS = {"#35d06a": "#1d6e3c", "#c8d64a": "#6b7322", "#ffb020": "#8a5a0c", "#ff4d4d": "#8c2626"}

WEAR_SCALE = (80.0, 100.0)         # the tyre bar runs from 80% left (empty) to 100% (full)

LOCK_SLIP = 0.15             # a wheel this much slower than the car, with the brake on: locking

LOCK_MIN_SAMPLES = 4         # for this many samples at 60 Hz (0.07 s) or more

LOCK_WARN_LAPS = 3           # a corner that locked on this many laps gets the warning next time

LOCK_WARN_SHARE = 0.25       # ... and on at least this share of the laps driven

LOCK_WARN_STINT_LAPS = 3     # warned on the first flying laps of each run

WHEEL_NAMES = {"LF": "left front", "RF": "right front", "LR": "left rear", "RR": "right rear"}

FUEL_MARGIN_LAPS = 0.2   # fuel to add covers the laps to go plus this spare (Andres, rev 6.0)
FUEL_DOUBT_S = 2.0       # the lap count is too close to call when this many seconds...
FUEL_DOUBT_LAP_S = 0.3   # ...plus this much per lap still to go would change it
STOP_LOSS_S = 28.0       # time a pit stop costs against a green lap, until your own is measured
FORMATION_LAPS = 0.6     # fuel used before the start line, in laps, until measured (Monza 0.57, Cadwell 0.61)
PIT_SET_SHORT_L = 0.15   # the pit menu this much under the amount needed is worth saying...
PIT_SET_OVER_L = 1.0     # ...and this much over it
PLAN_CHANGE = 0.05       # fuel plan said again when the amount moved more than 5 percent plus a litre

FUEL_CALL_LAPS = 5       # in a race, repeat the fuel call this often

SESSION_CHECKERED = 5    # iRacing SessionState: 4 racing, 5 chequered flag shown, 6 cool-down

LITRES_PER_GALLON = 3.78541

TRAFFIC_GAP_S = 0.35        # car ahead closer than this, at your speed, into a braking zone: warn

TRAFFIC_NEAR_M = 30.0       # ... or within this many metres

TRAFFIC_CLOSING_MS = 4.0    # ... and closing at this speed or more

TRAFFIC_LOOK_S = (1.4, 2.2) # warn this long before your braking point

TRAFFIC_MIN_GAP_S = 8.0     # at least this long between two traffic calls; one per lap, and not the

TRAFFIC_TEXT = "Car ahead. Brake early"
APEX_KEEP = 60              # passes kept per corner
APEX_MIN_OFFS = 3           # a corner needs this many exit offs ...
APEX_MIN_CLEAN = 6          # ... and this many clean passes before it can have an apex limit
APEX_MIN_SCORE = 0.5        # share of offs at or over the limit minus share of clean passes over it
APEX_MIN_SHARE = 0.6        # at least this share of the passes over the limit went off
APEX_GOOD_KPH = 5.0         # "good" only within this much under the target: slower is safe, not better
APEX_SEED_FILES = 6         # telemetry files read the first time a car and track have no passes
TRAFFIC_LEVELS = (2,)       # coaching levels where the car-ahead call is spoken (rev 5.2: level 2 only)

SLIDE_YAW = 0.35            # rad/s of yaw against the steering: the rear is stepping out

SLIDE_MIN_S = 0.2           # a slide this long or longer counts

SLIDE_BRAKE = 0.15          # brake pedal during the slide that counts as braking in it

SLIDE_CALL_GAP_S = 20.0

SLIDE_TEXT = "No brake in a slide"

RACE_QUIET_LAPS = 3         # race: laps 1-3 without coaching cues (incidents and warnings still)

RESET_LAPS = 5              # a 2x or contact up to this lap: "Reset", and three more quiet laps

WARN_COUNT = 2              # off the track at a corner on this many of the last 5 laps: warn before it

TYRE_BASE_LAPS = (2, 6)     # laps on the set that make the stint's own baseline

TYRE_GOING_OFF_KPH = 2.0    # apex speed down this much (median of the corners, last 3 clean laps)

TYRE_MIN_AGE = 8            # no "going off" call before this many laps on the set

WEAR_HARD_RATIO = 1.2     # tyre energy of the last 2 laps over laps 2-6 on the set

PUSH_SLIDE_S_PER_KM = 0.08  # counter-steer time per km that counts as pushing hard

TYRE_CALL_LAPS = 5          # at most one spoken tyre call every this many laps

AUTO_REF_LAPS = 4         # clean flying laps before the coach builds its own reference

AUTO_REF_ANY_LAPS = 6     # ... or this many laps in all, when at least one was clean

REF_UPGRADE_S = 0.05     # a clean lap this much under the reference file replaces it

WWW_BUFFER_S = 30.0      # how far back the "what went wrong" key looks

WWW_HZ = 60

SLIDE_YAW = 0.15         # rad/s of yaw against the steering: the rear is stepping out

SLIDE_MIN_S = 0.15

SPIN_YAW = 1.2           # rad/s: turning faster than any corner needs

OFF_MIN_S = 0.05         # off the racing surface this long

WHERE_EXIT_M = 250.0    # up to this far into a straight, a mistake is on the corner exit

WHERE_BEFORE_M = 400.0  # this close to the next corner, it is "before" that corner

CLUSTER_S = 3.0          # events this close together are one mistake; the first one is the start

INCIDENT_EXPLAIN_S = 3.0 # after an incident, explain it in the log this much later (not spoken)

HEARTBEAT = [time.time(), False]    # last loop tick, and whether a freeze should be reported (only in the loop)

FREEZE_S = 15.0

HERE = Path(__file__).resolve().parent.parent      # D:\iRacingCoach (the package sits inside)
LAP_CARD_S = 7.0            # the lap card stays this long after the line
LAP_CARD_MIN_S = 3.0        # ... and at least this long before a cue may replace it
LAP_CARD_FULL_S = 0.5       # a corner this much off fills the bar
SPEECH_STALE_S = 8.0        # a coach or lap line not said within this long is dropped
SPEECH_STALE_LAP_S = 15.0   # a lap time waits up to this long
SPEECH_STALE_INFO_S = 30.0  # other lines wait up to this long
SPEECH_REPEAT_S = 10.0      # the same line is not said twice within this long
SPEECH_BRAKE = 0.25         # brake pedal above this: coach, info and lap lines wait
REPLAY = []                 # the .ibt files being replayed (empty when live)
SETTINGS_CHECKS = {         # key: (type, low, high) - a bad value falls back to the default
    "volume": (int, 0, 100), "level": (int, 1, 5), "cue_advance_s": (float, 0.0, 1.5),
    "fuel_margin_laps": (float, 0.0, 5.0), "coach_cues_per_lap": (int, 0, 20),
    "lap_time": (bool, None, None), "race_panel": (bool, None, None), "lap_card": (bool, None, None),
    "apex_calls": (bool, None, None), "low_priority": (bool, None, None),
    "traffic_warnings": (bool, None, None), "slide_calls": (bool, None, None),
}
CAR_PROFILES.setdefault("bmwm2g87", {"name": "BMW M2 Racing", "class": "GT4", "abs": True, "tc": True,
                                     "brake_bias": None})   # bias is set in the garage

__all__ = ['LAP_CARD_S', 'LAP_CARD_MIN_S', 'LAP_CARD_FULL_S', 'FUEL_DOUBT_S', 'FUEL_DOUBT_LAP_S', 'STOP_LOSS_S', 'FORMATION_LAPS', 'PIT_SET_SHORT_L', 'PIT_SET_OVER_L', 'PLAN_CHANGE', 'APEX_KEEP', 'APEX_MIN_OFFS', 'APEX_MIN_CLEAN', 'APEX_MIN_SCORE', 'APEX_MIN_SHARE', 'APEX_SEED_FILES', 'APEX_GOOD_KPH', 'TRAFFIC_LEVELS', 'REPLAY', 'SPEECH_STALE_S', 'SPEECH_STALE_LAP_S', 'SPEECH_STALE_INFO_S', 'SPEECH_REPEAT_S', 'SPEECH_BRAKE', 'SETTINGS_CHECKS', 'AUTO_REF_ANY_LAPS', 'AUTO_REF_LAPS', 'BB_BALANCE_FRONT', 'BB_BALANCE_REAR', 'BB_COUNTERSTEER_S', 'BB_LOCK_S', 'BB_MIN_ZONES', 'BB_SHARE', 'CAR', 'CAR_PROFILES', 'CAUSE_APEX_KPH', 'CAUSE_BRAKE_M', 'CAUSE_BRAKE_MAX_M', 'CAUSE_COAST_S', 'CAUSE_RELEASE_KPH', 'CAUSE_THROTTLE_M', 'CLUSTER_S', 'DAMP_WETNESS', 'DEFAULT_KEYS', 'DEFAULT_OVERLAY', 'DEFAULT_SETTINGS', 'DIP_DROP', 'DIP_MATCH_M', 'DRY_LINES', 'FIRST_HIT_DROP', 'FIRST_HIT_S', 'FOCUS_MIN_S', 'FREEZE_S', 'FUEL_CALL_LAPS', 'FUEL_MARGIN_LAPS', 'HEARTBEAT', 'HERE', 'INCIDENT_EXPLAIN_S', 'LAPTIME_WAIT_S', 'LEVELS', 'LEVEL_NAMES', 'LIMIT_CALL_LAPS', 'LIMIT_COUNT', 'LIMIT_LAPS', 'LITRES_PER_GALLON', 'LOCK_DECEL_DROP', 'LOCK_HOLD_S', 'LOCK_MIN_SAMPLES', 'LOCK_SLIP', 'LOCK_WARN_LAPS', 'LOCK_WARN_SHARE', 'LOCK_WARN_STINT_LAPS', 'MAX_SPOKEN_DELTA', 'MAX_STEP_PCT', 'MIN_SPEED_FOR_FPS', 'OFF_MIN_S', 'OFF_TRACK_S', 'ONE_PRESS_ACTIONS', 'PUSH_SLIDE_S_PER_KM', 'Path', 'RACE_QUIET_LAPS', 'RECOVERY_MATCH_M', 'REF_STEER_MAX', 'REF_UPGRADE_S', 'RELEASE_LEVEL', 'RESET_LAPS', 'REVISION', 'SESSION_CHECKERED', 'SHORT_OFF_S', 'SLIDE_BRAKE', 'SLIDE_CALL_GAP_S', 'SLIDE_MIN_S', 'SLIDE_TEXT', 'SLIDE_YAW', 'SPIN_YAW', 'SPLIT_ROOM_S', 'STRAIGHT_LIFT_S', 'TRAFFIC_CLOSING_MS', 'TRAFFIC_GAP_S', 'TRAFFIC_LOOK_S', 'TRAFFIC_MIN_GAP_S', 'TRAFFIC_NEAR_M', 'TRAFFIC_TEXT', 'TYRE_BASE_LAPS', 'TYRE_CALL_LAPS', 'TYRE_GOING_OFF_KPH', 'TYRE_MIN_AGE', 'VAR_CALL_LAPS', 'VAR_CORNER_LAPS', 'VAR_LAPS', 'VAR_STD', 'VOICE_DIR', 'WARN_COUNT', 'WEAR_COLOURS', 'WEAR_FILLS', 'WEAR_HARD_RATIO', 'WEAR_SCALE', 'WET_REF_LAPS', 'WHEEL_NAMES', 'WHERE_BEFORE_M', 'WHERE_EXIT_M', 'WIDE_CALL_LAPS', 'WIDE_GAIN', 'WIDE_LAPS', 'WIDE_LOCK', 'WIDE_MIN_RAD', 'WIDE_RISK', 'WIDE_THROTTLE', 'WWW_BUFFER_S', 'WWW_HZ', 'argparse', 'csv', 'ctypes', 'datetime', 'deque', 'hashlib', 'json', 'math', 'os', 're', 'statistics', 'sys', 'threading', 'time', 'tyre_model']
