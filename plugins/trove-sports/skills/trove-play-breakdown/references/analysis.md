# Evidence and coaching frameworks

Create a ledger before commentary: source time/frame, visible action, consequence,
confidence, alternative, and the overlay that will make the finding clear. Include
successful earlier actions when explaining a later loss. Preserve uncertainty when
camera angle, motion blur, missing audio or an occlusion prevents a firm conclusion.

For a long game, first scan the whole requested interval, mark relevant episodes and
review each closely. Keep the reviewed time range with any event counts. A single
camera view rarely supports precise distances, speeds or complete off-ball attribution.

For one rally, review from the serve through the confirmed point-ending action. Number
touches separately for each team and possession. An earlier poor second ball may still
be recovered; do not call it the point-losing error if the rally continues. Give the
later sequence its own chapter: first touch/dig, second touch, converging players,
third/final contact, body position, flight, net or floor and result. Adapt touch limits
to the sport. Explain each visible contributor with its own frame, cue and illustration;
keep inferred biomechanics and approximate diagram positions explicitly uncertain.

## Sport-specific questions

| Sport family | Trace the sequence | Coaching alternatives to test against footage |
| --- | --- | --- |
| Volleyball / beach | serve → reception/dig → second-contact decision → approach → attack or error | Early call, stable base, square to target, high/off-net escape ball when out of system; distinguish serve quality from later contacts |
| Basketball | transition → spacing/screen → advantage → pass/shot → rebound | Passing window, help rotation, weak-side spacing, shot selection and box-out; separate turnover from the pressure that created it |
| Soccer / futsal / hockey | build-up → pressing trigger → support options → loss → defensive recovery | Body orientation, cover shadow, support angle, compactness and transition reaction |
| Tennis / badminton / table tennis / pickleball | serve/return → shot pattern → recovery → opponent contact → decisive error | Contact position, balance, recovery base, depth and placement; do not infer spin from an unreadable ball |
| Handball | transition → width → crossing/screen → penetration → shot | Timing, defensive handover, spacing and goalkeeper angle |
| Rugby / American football | phase/snap → assignments visible on screen → pressure → release/contact → result | Support, protection, leverage and decision windows; missing formations or off-screen action remain unknown |
| Baseball / softball / cricket | delivery → preparation → contact → ball flight → fielding/running outcome | Balance, timing, visible contact and field placement; use a custom field profile and keep inferred spin or launch measurements uncertain |
| Golf / other target ball sports | setup → backswing → impact → launch → result | Visible alignment and balance; avoid asserting club-face angle, spin or carry from an uncalibrated camera |
| Other ball games | establish possession/contact rules and scoring sequence first | Load generic/custom court and ball profile, then use the sport's vocabulary |

## Commentary and pacing

Use two roles when useful: brief energetic play-by-play over the live sequence, then an
analyst explaining replay evidence. Prefer concrete verbs, short sentences and one point
per visual cue. Speak the observed consequence before the recommendation. Avoid
judgmental labels about a player; describe the movement and the available option.

A useful short structure: context → live sequence → successful first action → contributing
problem → decisive freeze/contact → result → illustrative alternative → 2–3 coaching cues.
For a full game, group episodes by recurring pattern and show both good and poor examples.

A tactical diagram uses approximate positions unless calibrated. Mark it illustrative.
Color-code actual and alternative paths, and state when an arc is an illustration rather
than a measured flight. Smooth a ball trail separately for each uninterrupted flight;
never force a pretty curve through a deflection or camera cut.

## Portrait coaching evidence and abstention

When building an opt-in `portrait-coach` short (see [portrait](portrait.md)), start from
clean original footage and separate observed play from coaching advice:

- **Ledger before attribution.** Record possession, touch order, source window, native
  contact frame, evidence, `actor` or `null`, `review` (`confirmed`, `uncertain`,
  `candidate`, `rejected`), consequence and uncertainty. Proximity on a 2D board or
  projected image never establishes who played the ball; when frames overlap or occlude
  the contact, keep `actor: null` and neutral wording.
- **Model proposals require permission and local verification.** The workflow needs no
  model, network or API key. If an optional video or audio tool proposes candidate
  windows, ask the user for permission before transmitting any frames or audio, store
  proposals as `state: "candidate"` with `actor: null` (see
  [candidate packet example](examples/candidate-packet.json)), and inspect native frames
  locally before confirming any event.
- **Explicit fallbacks and four-part close.** Missing depth (`flight` XYZ) must degrade
  visibly (`board` or `detail`, marked `NO DEPTH DATA`) rather than implying exact
  clearance. Reserve the observed `outcome` and four clearly separated recommendations:
  `team`, `player`, a measurable `drill` (`reps` and `target`), and one `cue` for the
  next game. Flag footage with burned-in names (`embedded_names: true`) for human review.
