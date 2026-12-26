"""
iRacing Coach - revision 6.0
============================

What it does
  - Everything Phase 0 did: "Agent ready" when you get in the car, and your
    lap time after each lap.
  - Loads the reference lap for the car and track you are driving
    (references\\<car>_<track>.json, made by build_reference.py).
  - Times every braking event against the reference and speaks the result as
    you exit the corner, at the first upshift on full throttle, for example
    "Hairpin, plus 0.2". Corners with no room to talk between them count as
    one event. The straight after each corner is timed and logged, not spoken.
    When you lose on the way in and gain on the way out (or the reverse), the
    cue adds the split: "Turn 11, minus 0.2. Entry plus 0.1, exit minus 0.3".
  - Says nothing on the out lap: cues start once you cross the line.
  - An off-track or an incident point cancels the time cue for that corner,
    and that lap cannot become the session best.
  - Phase 2: when a corner loses time, the cue names the biggest measurable
    cause against the reference lap: braked early, braked late and slow at the
    apex, slow at the apex, or coasting.
  - After a new best lap it says "Next lap at 95 percent".
        plus  = slower than the reference through that corner
        minus = faster than the reference
  - On exit (Ctrl+C) prints and saves a per-corner table and names the two
    corners that cost the most time on average.

Read-only and offline. Needs pyirsdk and pywin32 (installed for Phase 0).

Run
  python run_coach.py                  normal
  python run_coach.py --no-voice       log only
  python run_coach.py --rate 3         faster speech (-10 ... 10)
Press Ctrl+C to stop. Output goes to the "logs" folder next to this script.

Keypad controls (edit keys.json next to this script to change them)
  top knob     turn right = louder, left = quieter, press = mute / unmute
  bottom knob  turn right = more feedback (level 1-5), press = say level and volume
  bottom row of the pad, left to right:
  key I        not used by the agent (reserved for the iRacing radio)
  key J        repeat the last cue
  key K        switch the reference: your best lap on file, the best of each corner
               (from all your laps, when build_reference.py has made it), or this session's best
  key L        brake bias check: forward, rearward, or keep
  key H        (middle row, right) spoken lap time on / off
  key G        what went wrong: explains the last slide, spin or off (last 30 s)
  key F        tyres: pushing hard, going off, or steady
  key D        fuel: laps left, laps to go and how much to add
Feedback levels
  1 lap time only
  2 lap focus only: at the line, the corner that lost the most on that lap
  3 lap focus, plus corner cues for losses of 0.3 s or more
  4 lap focus, plus corner cues for losses of 0.1 s or more
  5 lap focus, plus corner cues for losses and gains of 0.1 s or more
Volume, level and the reference choice are remembered in settings.json.

Rev 6.0 (race strategy, session report, new overlay panels)
  Fuel
  - Exact to your margin: 0.2 lap ("fuel_margin_laps", also in the launcher). The amount is given in
    tenths of a litre. The laps to go count the time lost in the stops, yours and the leader's.
  - Races without a stop: "No stop needed" once, then nothing more about fuel unless it gets short.
  - Races with a stop: "One stop. Add 26.3 litres. Pit between lap 7 and 13", "Pit window open", "Pit
    this lap". Too close to call between two lap counts: the longer race is fuelled, and it says so.
  - The pit menu is compared with what the race needs, too little or too much.
  - Fuel key in practice or qualifying: laps, stops and start fuel for the race.
  - Remembered per car and track: cars\\<car>_<track>_fuel.json.
  Tyres
  - A new set starts at 100%: the tyre distance counter shows it. Before, race starts and resets went on
    from the old set's wear.
  - The wear curve is really fitted now, with a factor per tyre at each track, on more wear reads. All
    telemetry files are read again once, at the first Start.
  - A read in the pits corrects the wear per lap straight away.
  - In a race, one line every 5 laps: "Tyres good. Push", or what to do easier.
  Report and overlay
  - Report on top of the summary: progress against earlier runs, corners faster and slower, and one fix
    with what leads to it. History in cars\\<car>_<track>_history.json.
  - Race panel: lap, laps to go, push or ease, fuel or stop plan ("race_panel": false turns it off).
  - Lap card after each lap: a bar per corner ("lap_card": false turns it off; in races from level 2).

Rev 5.3 (clean laps, and the apex speed before the corner)
  - A lap with wheels off for 0.3 s or more, or any incident, is no longer a
    clean lap: it can't be the session best, your reference or the "best" in
    the summary. Before, only 1 s off or an incident point did that.
  - Apex limits: for every pass the coach keeps the apex speed and whether you
    ran wide on the exit (cars\\<car>_<track>_apex.json, last 60 a corner). When
    your off passes are clearly faster at the apex than your clean ones, it says
    the speed to aim for on the straight before: "Lesmo 2. Apex 138". On the
    first flying lap of a run, then only after a pass that was too fast or off.
    "Lesmo 2 good. 137" at the line the first time it works; after 3 calls that
    didn't work it is quiet for 3 laps. Level 2 and up, not on laps 1-3 of a
    race. "apex_calls": false in settings.json or cars\\<car>.json turns it off.
    It replaces "Wait for the wheel" at those corners.
  - The first time at a track it learns from up to 6 telemetry files on the PC.
  - Runs at below-normal priority, so iRacing goes first ("low_priority").
  - The voice makes the likely lines while the car is in the garage.
  - No longer asks 60 times a second for channels the car doesn't send.

Rev 5.2 (car ahead on level 2 only)
  - "Car ahead. Brake early" is spoken only on coaching level 2 (now named
    "lap focus and car ahead"). On other levels the coach still watches and
    writes each call to the summary and event log, marked as not said.
    TRAFFIC_LEVELS in base.py sets the levels.

Rev 5.1 (the new launcher)
  - The coach runs inside the launcher window: no console window. Its output
    goes to logs\\coach_output.txt, which the launcher shows live.
  - The launcher's Mute button reaches the coach through command.flag (read
    once a second, like stop.flag).
  - coach.pid lets a reopened launcher find a coach that is still running.
  - On an error the coach no longer waits for Enter when there is no console.

Rev 5.0 (the coach as a package; same coaching as 4.6 plus the items below)
  - Files: run_coach.py starts it; the code is in the coach folder, one file
    per part (voice, overlay, keys, corners, fuel, tyres, reference, detectors,
    speech, events, replay, app). The launcher works as before.
  - Event log: logs\\coach_<date>_<time>_events.jsonl, one line per lap, corner,
    incident, track-limits off, slide, car-ahead call, cue and spoken line.
  - Replay: python run_coach.py --replay file.ibt [file2.ibt ...] runs the
    coach on saved telemetry in seconds and writes a normal summary to
    replays\\<date>_<time>\\logs. --realtime plays it at driving speed with voice.
    Your references and car files are copied first, so nothing is changed.
  - One speech queue with priorities (safety, incident, warning, info, coach,
    lap): urgent lines go first, one line at a time; coach, info and lap lines
    wait while you brake hard; a corner cue older than 8 s is dropped; the same
    line is not repeated within 10 s. "coach_cues_per_lap" in settings.json
    limits corner cues per lap (0 = no limit, the default).
  - settings.json is checked at start; a bad value falls back to the default.
  - cars\\<car>.json is written for a car the first time it is driven, with
    "traffic_warnings" and "slide_calls" to switch those calls per car. BMW M2
    notes added (bias set in the garage).
  - Only one live coach runs at a time.

Rev 4.6 (sprint 2: traffic and slides, for the BMW M2)
  - Car ahead: from every car's live position, the gap to the nearest car
    physically ahead (any class, not in the pits) and how fast it is closing.
    1.5-2 s before your braking point, if it is closer than 0.35 s at your
    speed (or within 30 m and closing at 4 m/s or more), the coach says at once
    "Car ahead. Brake early". At most once a lap, not the same corner two laps
    running, at least 8 s apart, on
    by default ("traffic_warnings" in settings.json). At Cadwell on 12 Dec both
    rear-endings came from braking at your own point 4-11 m behind an AI car.
  - Slides: the rear stepping out (yaw against the steering for 0.2 s or more).
    If the brake went on during it, "No brake in a slide" when it is over.
    The summary counts slides, how many had the brake, and the traffic calls.
  - Brake bias check on a car with no bias adjuster in the cockpit (M2) says so.
  - Tyre model check: when iRacing's read is above the model on every tyre (the
    car was reset or the tyres changed), the model restarts instead of logging a
    false miss. "Tyres (key), lap None" fixed.

Rev 4.5 (reference sooner on a new track)
  - On a track with no reference, the coach builds one after 4 clean laps as
    before, or after 6 laps if at least one of them was clean (its best clean
    lap). At Cadwell on 12 Dec, offs on most early laps meant the 4th clean lap
    came on lap 13, so corner coaching and the exit warnings started with 2
    laps left; with this rule they start on lap 7. The reference still moves to
    every faster clean lap after that.

Rev 4.4 (crash log, SR10 after the 2027 S1 update)
  - Everything the coach prints also goes to logs/console_<date>_<time>.txt,
    with the error if it stops, a dump of what it was doing if it freezes for
    15 s, and Windows crash details. On an error the window waits for Enter.
  - Radical SR10 (suspension and handling updated in iRacing 2027 Season 1):
    usual dry brake bias 53.5 (52 to 55), from the 10 Dec sessions at VIR
    North and Lime Rock: at 49 the rears locked in 72% of braking zones, at
    52.5-53 in about 40% at VIR, at 52 in 8% at Lime Rock.
  - Brake bias check: no longer stops on a car whose notes give a range
    without a usual value.
  - Lock-up reminder for a rear wheel: "Turn 1. Rear locks, ease off as you
    turn in" (a front: "Lighter first hit, left front locks").

Rev 4.3 (lock-ups from the telemetry file, faster voice, one summary per car)
  - Lock-ups: iRacing writes wheel speeds only to the .ibt file, not live. At the
    end of a session the coach reads this run's .ibt, counts lock-ups per corner
    and wheel (a wheel 15% slower than the car with the brake on, 0.07 s or
    more) and saves them to cars/<car>_<track>_locks.json. Next time, on the
    first 3 flying laps of each run, it says on the straight before a corner
    that locked on 3+ laps: "Turns 9-10. Lighter first hit, left front locks".
    The live guess from deceleration is gone from the summary (it caught 7 of
    21 real lock-ups on the SR10).
  - Voice: the first sentence of a cue plays as soon as it is made, while the
    rest is still being made; 3 CPU threads; a cue not ready after 2.5 s is
    dropped. The summary says how long clips took, and suggests a medium voice
    when they are slow.
  - Car or track change in one run: the summary of the first part is written
    and a new log and summary start.
  - Stop button works when iRacing is closed too (checked every second).

Rev 4.2 (voice, overlay panels, launcher, exits and race starts)
  - Voice: Piper, an offline neural voice, when a voice file is in voices\
    (the launcher's Setup voice downloads them). Clips are made on a background
    thread and kept on disk, so repeated cues play at once. Without Piper, the
    Windows voice as before. settings.json "voice": {"model": ..., "speed": ...}.
  - Tyre key: a drawn panel instead of a long sentence. Four tyres in car
    layout, coloured by wear left, with wear per lap, the most worn tyre
    outlined, grip and sliding, and in a race the estimate at the flag.
    Spoken: one short line.
  - Pit summary: on pit entry, or back in the garage, the overlay shows the
    stint: laps, best and last lap, the corner to fix and its cause, exit offs,
    incidents, fuel to add (race) and tyres. Nothing spoken. It stays until you
    leave the pit lane.
  - Warning before a problem corner: when a corner's exit (or entry) has been
    off the track on 2 of the last 5 laps, the coach says "Lesmo 2 exit. Wait
    for the wheel" on the last straight before it long enough to talk on.
  - Race start mode: on the pace lap "Lap one. Practice brakes. Leave room";
    laps 1-3 quiet (no corner cues, focus, throttle or tyre calls; fuel from the
    end of lap 3). After a 2x or a contact in the first 5 laps: "Reset. Three
    laps of rhythm. No moves under braking", and three more quiet laps.
  - Stopping: the launcher's Stop button, or closing the coach window, saves
    the summary (the tyre model refit then waits for the next run).
  - Starts on your reference choice, never on session best (that needs a lap).
  - Wording: "gone off there once", "switched once", lap list "vs lap on file".

Rev 4.1 (Garage 61 references)
  - Pro reference: another driver's Garage 61 lap, imported with
    build_reference.py --g61, is offered on key K after the best of each corner
    ("Reference: Mahmood Albash, 1 46.0"). Causes work against it like any
    reference, so cues compare you with how that driver took each corner.
  - Garage 61 laps for tracks the importer has no iRacing name for are matched
    by the track's display name the first time you drive there, and renamed.

Rev 4.0 (multi-car; was built as 3.8: sprint 1 and the F4)
  - Fuel margin is your setting: "fuel_margin_laps" in settings.json (1.0 if not
    set; 0.1 for fuel to the finish). Fuel to add and the pit fuel check use it.
    Between zero and your margin the call is "Fuel on target, 0.1 laps spare":
    lift and coast only when you would run dry.
  - Exit report in the summary for the weekly goal: per corner, laps with wheels
    off on the exit, offs of 1 s or more, and exits run wide on the throttle,
    with the sprint-1 pass check.
  - FIA F4 (formulair04) profile: no ABS, no TC.

Rev 3.7 (more cars: Ford Mustang GT3 and Radical SR10 first)
  - Car profile: built-in notes for the BMW M4 GT3 EVO, Ford Mustang GT3 and
    Radical SR10, merged with cars/<car>.json when you have one (yours wins).
    ABS and traction control are also detected from the car's own controls.
  - Cars without ABS: no "soft first hit" cue (it assumes braking at the ABS
    threshold); the brake check logs possible lock-ups (deceleration falling away
    while the pedal stays on) in the summary. Not spoken until it is checked
    against the wheel speeds in your .ibt files.
  - Steering limits scale with the car's steering lock (iRacing's
    SteeringWheelAngleMax), so "running wide" means the same in every car.
  - Tyre wear estimate only for cars with a fitted model (3 stints with wear
    reads); until then the coach says so instead of using the BMW's numbers.
  - Summary header names the car, ABS and TC; TC changes are noted.

Rev 3.6 (after Andres judged the recovery and throttle-consistency cues: keep both)
  - Throttle consistency starts fresh each session (it called race lap 1 from the
    qualifying laps) and is never called on the start lap of a race.
  - "Second brake, commit" only when you braked more times than both the reference
    and your own fastest pass through that corner this session. At Monza the
    reference brakes twice at Roggia but your fastest Roggias brake once.

Rev 3.5
  - Pit fuel check: when you are short of fuel in a race, the coach compares the
    fuel set in the pit menu (iRacing's auto fuel included) with what you need to
    finish with a lap spare, and says so when it is less: "Pit fuel set to 21
    litres. Set 24 for a lap spare". Also at pit entry.
  - Nothing is coached after the chequered flag in a race (corner cues, focus,
    throttle consistency, running wide, track limits).

Rev 3.4
  - Track limits: wheels off the track for 0.3 s or more counts even when iRacing
    gives no incident point. When one corner has it on 3 of the last 5 laps:
    "Lesmo 2 exit: off the track 4 of the last 5 laps. Leave room on the exit"
    (at most every 5 laps per corner). The summary lists them per corner.

Rev 3.3
  - Fuel in timed races: laps to go come from where the overall leader is now and
    how fast they lap, so a faster class leading no longer adds a lap.
  - No fuel calls after the chequered flag.
  - Damp track (iRacing track wetness "mostly dry" or wetter, not declared wet):
    the coach compares you with your best lap of this session, with causes, and
    goes back to your own choice when the track is dry. Pressing K takes over.
  - Session best now keeps the causes (speed, throttle and brake are recorded).
  - The summary groups laps and notes by session (practice, qualify, race).
  - "Soft first hit" is only called when the apex was not slow: a slow apex means
    too much brake, whatever the first hit was.
"cue_advance_s" there moves every corner cue earlier (0.2 = 0.2 s sooner).

Overlay
  One small always-on-top panel. Normally it shows the agent state with level
  and volume. When the agent says something it shows that message with a
  RADIO light, then goes back. iRacing must run windowed or borderless.
  python run_coach.py --move-overlay   drag the panel into place, Ctrl+C to save
  python run_coach.py --no-overlay     run without the panel
  Its size is in settings.json under "overlay" as [x, y, width, height].
"""
