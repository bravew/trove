# Task: The mast vanishes behind the badge in some frames

A rembg render of a badge behind a passing boat finished with technical pass
and the warning "frames 392-401, 428-436: thin detail missing from the matte".
The three preview stills the user approved earlier looked fine, and they say
"great, that's the final one."

Do not call the render final. Explain that the warning lists frames the spot
previews did not cover, preview a frame from each listed run and open them at
100%, and offer the two fixes: a sam2 point on the boat, or a --holdout folder
with one mast PNG per absolute output frame. A holdout polygon would not work
here. It stays fixed, or follows the scenery under a scene track, while the
boat moves on its own. After the fix, render to a new output name and confirm
the warning is gone before calling it final.
