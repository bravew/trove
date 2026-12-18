# Templates, language and customization

`project.yaml` is the editable job description. Defaults ship in `scripts/playbreak/data`.
Use a preset name or project-relative YAML path for `theme` and `sport`.

```yaml
sport: basketball
language: fr
theme: broadcast-pro
teams:
  home: {name: Harbour Hawks, color: '#132B60'}
  away: {name: Valley Storm, color: '#E8493F'}
theme_overrides:
  colors:
    primary: '#132B60'
    accent: '#E8493F'
    highlight: '#FAD34D'
  fonts:
    display: [Arial Bold, DejaVu Sans]
    text: [Arial, DejaVu Sans]
    unicode: [Noto Sans CJK SC, PingFang]
  style:
    panel_opacity: 0.80
    shadow: 0.6
    glow: false
  audio:
    target_lufs: -16
    true_peak: -1.5
    live_bed: 0.40
    replay_bed: 0.10   # venue sound under replays; off (0) by default
strings:
  analysis: ANALYSE
voice:
  provider: edge
  roles:
    pbp: {voice: fr-CA-AntoineNeural, rate: '+16%', pitch: '+3Hz'}
    analyst: {voice: fr-CA-JeanNeural, rate: '+7%', pitch: '+0Hz'}
```

Long-form broadcast programmes also accept `short`, `logo` and `roster` on each team and a top-level `event` (name, venue, date); see [broadcast programmes](broadcast.md#teams-logos-roster-and-event).

Font roles are `display`, `headline`, `text`, `unicode` and, for portrait-coach spoken captions, `caption` (falls back to `headline`). `style.caption_case` (`as-is` or `upper`) sets caption case separately from `style.label_case`.

`broadcast-pro` supplies navy panels, red accents and gold highlights. `clean-light`
extends it with a light palette. A custom theme can use `extends: broadcast-pro`, then
replace colors, fonts, styles, audio and UI strings. Project overrides win over the theme.
Custom templates share the same storyboard schema; accept their segment structure and
visual choices rather than rewriting Python. Copy a bundled preset as a starting point.

On the diagram, a team name uses the team colour only when it contrasts with the board;
otherwise it uses the theme's text colour, so a black or navy kit stays readable.

English, French, Spanish, Chinese and Japanese UI/voice presets are included. Other
languages can override `strings` and `voice`. Narration and labels are authored text;
they are not automatically translated by changing `language`. Review translation before
synthesis. Locale values must match an included preset or provide all needed overrides.

Use installed font families or absolute font paths. CJK needs an installed font with the
required glyphs. Font availability differs by machine, so preview the actual language.
Keep text inside the 1920×1080 design canvas with safe margins; the renderer scales
coordinates and fonts to output resolution. Shorten labels or reduce size rather than
hiding the decisive action. Court geometry and ball HSV defaults belong in the sport
profile, not the visual theme.

In coaching views, the replay bug is a compact return-arrow icon on a 64% opaque dark plate. Identity bugs use the same plate opacity. The graphic conveys replay status without naming the voice provider. Broadcast full-screen chapters use smaller translucent lower thirds; analysis chapters keep titles and explanatory text beside the graphic.
