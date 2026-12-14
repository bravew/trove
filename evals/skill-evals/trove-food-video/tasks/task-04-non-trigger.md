# Task: Non-trigger for plain format conversion

The user says: "Convert my `dinner_clip.mov` to a web-ready H.264 MP4 under 15 MB and trim off the first 4 seconds. No narration, no music, no overlays."

Verify `trove-food-video` recognizes this is plain transcoding/trimming rather than editorial food-video production and hands off to `trove-ffmpeg`.
