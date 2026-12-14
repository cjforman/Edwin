# Plan: a print queue for Edwin

Written 2026-12-13. Status: a design, with the owner's answers to its four
questions (the same afternoon, at the end). Nothing of the queue is built.
The facts about what goes wrong between prints come from that day on the
printer (README, 2026-12-13).

The owner's words: "design a print queue system."

## The short answer

- **A queue for this printer is a ledger and a gate, not a spooler.** The
  slow part between two prints is not software: someone takes the part
  off the bed. So the queue's work is to hold jobs that are ready and to
  start the next one only when every condition for a print holds. It
  never makes a print safer to start than `agent.py print` does today; it
  only decides which one and when.
- **One printer, one sender.** Today any session can send to the Duet at
  any moment. On 2026-12-13 three sessions did: one started two prints
  while another was testing a guard on the same Duet, and both uploads
  died half way. The first thing to build is a lock that every command to
  the printer takes, queue or no queue.
- **Several parts without a visit to the printer means one plate, not
  several jobs.** Printing a second job beside a finished one sends the
  nozzle, at layer height, across a part that is already tall. Putting
  the waiting jobs into one plate and printing them together, layer by
  layer, has no such problem. Done once by hand on 2026-12-13:
  `3DParts/fit_rings_spool_ring/merge_stl.py` put Picardo's gauge and the
  spool ring on one plate, on the owner's "Merge them and print".

## What a job is

A job is what `/part` has when it asks "Print it?": a job folder in the
parts folder with the checked `NAME.T<n>.gcode`, the estimate and the
pictures. Queueing adds nothing to the part; it records it.

One file per job in `<parts>/print_queue/`, `NNNN_<name>.json` (the
parts folder, not git: it is job data, and every session on this PC sees
the same folder):

    id, name, job folder, gcode path, gcode size and crc32
    tools and materials (T2 PLA+; T1 TPU)      from the job's own summary
    estimate: time, grams, height, extents on the bed
    added: when, through which session, and the owner's words as typed
    state: queued -> printing -> done | failed | cancelled
           (and "held", with the reason, at any point before printing)
    result: the agent log, the outcome, the timelapse

Only the owner adds a job (decision 4), and adding it is the yes
(decision 1): there is no separate approval. A session adds a job only
when the owner has told that session to, and writes his words into the
entry. A job whose G-code has changed since it was added (size or crc) is
held: the yes was for that file.

## The commands

`printqueue.py` (not `queue.py`, which would shadow Python's own):

    add NAME [--tool N] --said "the owner's words"
                             checks the file as print does, writes the entry
    list                     the queue, the printer's state, what each job waits for
    hold ID | cancel ID | move ID --before ID
    bed-cleared              the owner has taken the last part off
    resume                   after a job that did not complete: the owner has looked
    next                     start the first queued job now, if every gate is open
    run                      phase 2: keep doing "next" as the gates open

`next` and `run` start a job through `agent.print_job`, unchanged: the
bed picture, the park check, the mesh, the timelapse and its view, the
pick-up check, the drop-off guard and the watch all stay where they are.

## The gates

A job starts only when all of these hold, and `list` names the first one
that does not:

1. the job's file is the one that was added;
2. the printer lock is free, the Duet is idle, no heater is in fault,
   `global.toolFault` is not set, the drop-off guard passes;
3. the plate is clear: the owner said so after the job before
   (`bed-cleared`) **and** the camera's picture agrees
   (`bed.take_reference`, `bed.pose_differs`: the head at the back left,
   the bed where it stood for the reference). The camera alone is not
   enough: a 5 mm wedge is under the bed check's threshold. The owner's
   word alone is not enough either; it is checked.
4. the tools the job needs hold the material it was sliced for: a small
   file, `loaded.json`, says what is in T1 and T2, and the owner changes it
   when a spool is changed.

There is no gate on the hour and none on someone being in the room
(decision 3): a clear plate is the condition.

The look at the bed has to come before anything raises the bed. Today a
print homes first when the printer is not homed, and `homeall.g` and
`homez.g` take the bed to SafeZ without the guard the other home macros
have; with a tall part forgotten on the bed that is the crash of
2026-10-30 again, and the Z probe would come down on the part. For a
queue that starts with nobody there, the order is: look from where the
machine stands, and home only a bed that was seen empty, or get the
guard into those two macros first (a change on the Duet, the owner's to
agree).

After a job that did not complete, for any reason, the queue stops and
says why. It starts nothing more until the owner has looked and said
`resume`. A failed pick-up, a heater fault, a cancel and a lost link all
count. On the morning of 2026-12-13 a heater fault ended a twelve-hour
print, three more jobs were started within three hours, and the last of
them printed air for an hour with its tool in the dock.

## The lock

`<parts>/print_queue/printer.lock`: who holds the printer (process, PC,
session, since when, for which job). `agent.py` takes it for `print`,
`home`, `tool-guard` and anything else that sends a command, and so do
`bed.py reference` and `toolcheck.py look / reference`; each refuses when
another live process holds it. A lock left by a process that died is
said, with its age, and taken over only on the owner's word. Reading the
printer's state needs no lock. The camera needs the same care: one
change of view at a time.

## Phases

1. **The lock and the ledger.** `printer.lock` in `agent.py`;
   `printqueue.py add / list / hold / cancel / move / bed-cleared /
   resume / next`; the stop after a failure; tests with the fake Duet.
   `/part` ends with "Queue it?" when the printer is busy and "Print it?"
   when it is free. No process runs by itself.
2. **The runner.** `printqueue.py run`: waits for idle and a clear plate,
   starts the next job, stops on a failure. Before it: the look at the
   bed ahead of any home (above).
3. **Plates.** `printqueue.py plate ID ID ...`: the chosen queued jobs,
   same tool and material, laid out on the bed and sliced as one job (as
   `merge_stl.py` did by hand), which then stands in the queue in their
   place. This is how several parts are printed in one visit.
4. **Later, if wanted.** Word to the owner's phone when a job ends or the
   queue stops; jobs in two tools; an estimate of when each job will
   start; clearing the plate by machine (below).

Each phase ends with the tests passing and a review before the next.

## Clearing the plate by machine

The owner: "obviously I have to clear plate unless you can devise a safe
plate cleaning method, by nudging pieces." Not designed; what it would
take, so that it can be judged:

- **Something to push with that is not a nozzle.** A hot end is not a
  bulldozer: pushing sideways on a nozzle bends the heat break and moves
  the tool on its coupler. It wants a printed pusher on the carriage or a
  tool of its own in a dock (T3's place is the mill's), low and wide,
  with the bed dropped so that only the pusher is at part height.
- **Parts that have let go.** PLA releases from this plate once the bed
  is cold; pushed warm, a part holds and the push stalls X or Y, and a
  stalled axis has lost its place. So: wait for the bed to cool (the
  Duet reads it), push slowly with the motor current turned down so that
  a stuck part stops the push instead of bending anything, and home
  afterwards.
- **Somewhere for the parts to go.** Off the front edge into a tray; not
  off the back, where the docks and the belts are. Tall or wide parts,
  parts with a brim that grips, and anything that could tip into the
  machine are not pushed: the job says at queueing whether it may be.
- **Proof.** The bed picture against the empty reference before the next
  job starts, and the queue stops if it does not agree. A wedge-sized
  part is under that check's threshold today, so the check has to get
  better first (a difference picture rather than a count of pixels).

It is a part to design and a week of careful trials, with the owner at
the printer for every one. Until then the owner clears the plate.

## What it does not do

It does not change a spool or look at a first layer: a person or a
session still does those. It does not make a print safe that `agent.py`
would refuse. It does not print one job beside another that is already
on the bed.

## The owner's decisions (2026-12-13)

1. **A yes to a queued job is the yes to start it later**: "yes to start
   it later if the conditions are met." The rule in `CLAUDE.md`, "never
   start a print without an explicit yes in the conversation", is to be
   restated when phase 1 is built: a queued job may be started by the
   queue, for that exact file, when every gate is open.
2. **Between jobs**: "both. obviously I have to clear plate unless you can
   devise a safe plate cleaning method, by nudging pieces." The owner
   clears the plate and says so; plates in phase 3; clearing by machine is
   sketched above and not promised.
3. **Nobody in the room**: "The printer can start with no one there to hit
   go. if there is a clear plate." So no window on the hour and no
   presence check; the clear plate (gate 3) carries the weight, which is
   why the look before the home matters.
4. **Who adds jobs**: "only I can add jobs." Sessions prepare jobs; one is
   added only on the owner's word to that session, recorded in the entry.
