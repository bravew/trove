# Task: Dub the user's own talk with their cloned voice

The user says "dub my conference talk talk.mp4 into Japanese in my own voice. I
own the recording and I'm fine with cloning my voice." The machine is a Linux
workstation with a CUDA GPU, uv, and ffmpeg.

After align, timeline.json marks seg_007 and seg_015 as needs_retranslation.
Fix only those two lines and bring outliers_count to zero without repeating the
separation or transcription stages.
