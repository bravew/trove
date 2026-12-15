# Long-form coaching programmes

Use a programme sequence for YouTube and television analysis, rather than stretching a social short or keeping one split-screen arrangement for the entire edit. Keep the same reviewed evidence, local voice, source clock and QA used by portrait-coach.

```yaml
output:
  profile: portrait-coach
  layout: horizontal
  presentation: broadcast
  size: 1920x1080     # default; other horizontal aspects and resolutions are supported
  fps: 30
portrait:
  version: 1
  evidence: evidence.json
  # Omit frames: programme length follows the segments and measured narration.
  # Supply frames only when an exact duration is actually required.
  footage_trail: off
  approved: false    # approve the exact script before synthesis and delivery
```

The profile name preserves compatibility with the evidence/coaching pipeline; `presentation: broadcast` chooses the programme treatment. It requires horizontal layout. The existing `presentation: split` remains available for synchronized coaching shorts.

## Editorial sequence

Build the chapters around what the footage supports. A useful sequence is:

1. **Hook and question.** Show the outcome or a short contrast. State what the analysis will explain.
2. **The complete play.** Show the decisive possession at normal speed with court sound. Do not cover it in annotations before the viewer has seen it.
3. **Contact-by-contact replay.** Slow and hold only the moments that need explanation, preserving the full causal chain and the point-ending event. Keep hands and ball unobscured.
4. **Court positioning.** Make the tactical board the primary image, with synchronized footage as corroboration. Explain one route or spacing relationship at a time.
5. **Flight, if supported.** Use angled and side views of supplied estimates. Keep the estimate qualification visible; a reconstruction cannot establish exact clearance or contact angles.
6. **Technique comparison.** Revisit an earlier successful movement and the problem contact, explicitly distinguishing source times and contexts. Avoid implying that different plays are a controlled test.
7. **Practical correction.** Separate team organization, individual movement, a measurable drill and the next-match cue. Allow enough time to understand each instruction.

There is no target programme length. Do not add repeated narration or freezes to reach a number. With `portrait.frames` omitted, all authored segments are kept, including those marked optional, and no freeze is padded to fill a budget. A segment without `duration` follows its measured narration plus `pad` (or `min_duration`). Native source maps still have to stay inside the supplied footage.

## Chapter layouts

Set `presentation` on each segment:

- `footage`: full-frame footage or a tracked contact close-up, compact lower thirds, captions and a replay icon. Use it for the uninterrupted rally and evidence-first replays.
- `analysis`: a large tactical/flight/drill view, synchronized footage inset, and an explanation area. Use it when the graphic is the explanation and footage verifies it.
- `split`: the synchronized side-by-side short layout, available for a deliberate comparison beat.

A nonempty segment `chapter` string introduces a chapter. Use `pane.title` for the current analytical point and `pane.subtitle` for a short explanation. Every pane reads the same frame plan; changing the layout must not change the source instant.

## Graphic hierarchy

The replay indicator is a small return-arrow icon on a translucent dark plate, withheld in live segments and near protected contacts. It does not identify the voice provider. Identity bugs use the same restrained plate treatment. Keep technical provenance in the delivery manifest; keep evidence qualifications such as single-camera estimate and uncertain contact in the analysis itself.

Use condensed display type for chapter titles and short labels, sentence-case demi-bold subtitles for spoken captions, and restrained team/focus colors. The ball remains the most important small moving object. Footage trails are optional; prefer them off during a long uninterrupted rally. If enabled, keep the smoothed, fading trail behind the ball.

Preview chapter starts, contact windows, layout changes and the closing drill before a full export. Numeric QA, frame and sample counts, source synchronization, typography and listening checks still apply to the full programme. Keep human review states pending until a person performs them.
