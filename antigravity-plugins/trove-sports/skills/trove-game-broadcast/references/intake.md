# Provider intake

Ask in one batch: recording path; sport; host and guest team names; game title;
venue and city; competition/date; scoreboard or timestamped scoresheet; final score;
optional team/game logos; optional roster (number, name, position, pronunciation);
preferred language, hosts and voices; desired output (`condensed`, `highlights`, `full`).

A field not supplied stays empty. For `generic` games add `points:` to each event.
For custom sports, supply a playbreak sport profile for court graphics. Verify use
rights for supplied logos and sound stings. The `match.yaml` skeleton is a guide,
not the source of facts: replace placeholders before voicing.

## Examples

```yaml
source: /absolute/path/match.mp4
sport: volleyball
language: en
mode: condensed
title: Regional Final
competition: City League
location: {venue: Harbour Sports Centre, city: Halifax}
logo: brand/league.png
teams:
  host:
    name: Harbour Hawks
    short: HAWKS
    color: "#D62638"
    logo: brand/hawks.png
    roster: [{number: 7, name: Alex Roy, say: "AL-ex RWAH", position: setter}]
  guest: {name: Valley Storm, short: STORM, color: "#46C8FF", roster: []}
hosts:
  - {id: lead, name: Sam, role: play-by-play}
  - {id: color, name: Jo, role: analyst}
notes: ["First time these teams meet in a final."]
final_score: {host: 3, guest: 1}   # volleyball: sets; basketball: points
```

Team and game logos must be job-local PNG, JPEG or WebP files (PNG preferred).
The recording may be outside the job. More than one input: combine clips into a
constant-frame-rate recording first and keep a time map back to the originals.
