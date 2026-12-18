# Optional gflow backgrounds

The skill works without gflow. First check whether gflow MCP is connected;
otherwise check for an installed and authenticated CLI. Do not install it or
sign in for the user. `gamecast` never submits a request: it lists possible
slots and imports a returned local file.

```bash
gamecast assets JOB plan
gamecast assets JOB request intro_background --video --max-credits 100
gamecast assets JOB import intro_background /path/to/download.mp4 --source gflow --spent 80
gamecast assets JOB approve intro_background
```

`request` records a slot before submission. Use the printed prompt, `16:9`,
and the printed `max_credits` (if video) with `gflow_generate_video` MCP.
When no MCP is connected use `gflow video t2v PROMPT --aspect 16:9
--max-credits N`. See current gflow docs for its active model and exact
parameters; do not choose a model scheduled for retirement. For an image
use `gflow_generate_image` MCP or `gflow image t2i PROMPT --aspect 16:9`.
Show the user the proposed slot list, image count and current credit balance
and get approval before submission. A team logo sent as an image reference
also needs the provider's permission.

Per game: up to eight images and 200 video credits, and no single video
request may exceed 200. The count and budget can be lowered in `match.yaml`
under `generated_media`; do not raise them without the user's request.
Images do not consume video credits but still count toward `max_images`.
After a request fails or times out, inspect gflow history before trying again.
If the slot was already requested, reuse the result. `--again` is reserved
for when the user asks to regenerate it. Do not regenerate an asset in the
same session just because a script, title or render setting changed.

Only use generated decoration: abstract title and score-card backgrounds,
a transition background, or an establishing shot labelled illustration.
Never send game frames, rosters or player photos to generation. Never
fabricate a winning play, player likeness, sponsor mark or crowd image
presented as the actual match. Keep names and scores out of the image
prompt; draw them over the generated art locally. The provider reviews each
asset before `assets approve`. Assets under `JOB/brand/` are reused on later
renders; run `gamecast rundown` again after approval.
