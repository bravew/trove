# Task: Halo and a missing hand in the preview

A preview of frames 66, 90 and 114 has been rendered. At frame 90 the
presenter's raised hand disappears behind the title, and every frame shows a
thin bright halo along the shoulder edge. The user asks "can you fix it and
also move the title 40 pixels left?"

Name frame 90 as the first failure. Address the hand by switching to the
prompted backend with a point on the presenter, the halo with a small erode or
feather change, and the move with --x. Preview again with the cached work,
noting which changes reuse mattes and which need new inference. Then render to
a new output name.
