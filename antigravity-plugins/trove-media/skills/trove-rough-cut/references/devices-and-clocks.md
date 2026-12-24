# Devices, clocks and places

Read this when `ingest` reports a missing offset, a clock suggestion, a split
recording, a void location or a file it could not read.

## What each clock is worth

| Source | Trust |
|---|---|
| Photo EXIF time with `OffsetTime` | High |
| File name time plus `creation_time` that differ by a whole quarter hour | High. The name holds local time and `creation_time` holds UTC, so the difference is the offset. |
| Photo EXIF time plus satellite time | High. Satellite time is UTC. |
| `creation_time` alone | UTC only. The local time stays unknown. |
| EXIF or file name time alone | Local only. Listed under `missing_offset`. |
| Embedded timecode | None. It is a label, and can run minutes away from the clock. |

This computer's time zone is never applied to an unlabelled time. Ask the user
where the camera was set, then record it:

```text
roughcut clock camera-b --utc-offset +08:00
```

## Correcting a wrong clock

- `clock_suggestions` lists devices whose recordings look shifted against
  another device. Treat it as a question for the user.
- `roughcut clock camera-b --offset -3.2s` moves every file of that device.
  `--from-media m014` takes the truth from a file that shows the same moment.
- Pass a media id instead of a device id to correct one file.
- Corrections are kept in `job.json` and applied again after every ingest.
  Source files are never changed.

## Files

- **Still copying.** A half-copied clip looks corrupt until the copy ends.
  `ingest` waits up to `--wait` seconds, then lists the file under
  `still_copying`. Run it again later. Never call such a file broken.
- **Unreadable.** Listed with a reason. The rest of the folder still works.
- **Camera previews** (`.LRF`, `.LRV`) become proxies when their length
  matches. They can run at half the original's rate, so map by time and never
  by frame number.
- **Split recordings** are joined only when device, sequence and timing agree.
- **Panorama tiles** are grouped with their panorama and never used as photos.
- **Variable frame rate** is recorded as `variable_rate`. Offer a constant-rate
  copy before a handoff to an editor.

ExifTool is optional. Without it, action camera and drone telemetry beyond the
basic tags is not read.

## Places

- A `0,0` or void reading means "no location". Ask for the place.
- Coordinates keep every digit from the source, with the accuracy the source
  gives. A long number from a coarse source is still coarse.
- A stop uses its best real reading. Readings are never averaged, because an
  average can land in a river.
- Names come from GeoNames, offline, and read "near X". A name is a label:
  correcting it does not move the pin.
- The first use downloads one GeoNames file to the user's cache and records its
  hash and date. `--geonames FILE` uses a local copy, `--no-places` skips names.
- Place names: [GeoNames](https://www.geonames.org/), CC BY 4.0. `credits.md`
  carries this line when a name is shown in the video.
