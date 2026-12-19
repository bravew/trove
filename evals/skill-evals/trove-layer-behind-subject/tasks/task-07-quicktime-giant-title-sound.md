# Task: QuickTime will not play it, and the title should be bigger

A first render of a 4K HLG HEVC drone clip put a bordered title behind a boat
from 12 to 16 seconds. The user says "it won't play in QuickTime, the original
does. Also put HARBOUR behind the buildings instead, giant, no border, with a
sound effect." A roofline has already been traced at reference time 14, and
the camera pans.

Check the delivered file's sample entry and the QA report before changing
anything; an HEVC delivery must be tagged hvc1. Start the new title from the
giant-title preset with the track backend, scene lock and --fill-below so no
letter shows over the river below the roofline. Write a whoosh and impact cue
sheet with sfx.py into the job, mix it with --audio-path at the window start,
preview entrance, settle and exit, and render to a new output name. Report the
sample entry, that the original audio sits under the effects, and that
listening and HDR review remain unchecked.
