# trove-research

Cited deep research and last-30-days social research, installable as one plugin.

| Skill | Coverage | Auto-attach |
|-------|----------|-------------|
| `trove-pulse` | Reddit, X, YouTube, Hacker News, GitHub, Polymarket, web | no |
| `trove-deep-research` | Broad or multi-angle topics on the open web, with a cited report and labeled evidence. Not offered in Claude Code | no |
| `trove-pulse-cn` | Weibo, Xiaohongshu, Bilibili, Zhihu, Douyin, WeChat, Baidu, Toutiao | no |

None of these skills auto-attaches. Invoke them by name, description, or trigger.

## Installation

```bash
./setup --role pm
./setup --role dev
```

Claude Code has its own `/deep-research`, so `trove-deep-research` is turned off
there. It stays available in every other supported tool.

For the two pulse skills, no API keys and no `pip install` are required for the keyless baseline.
Optional credentials and the CN crawler extras (`jieba`, Playwright) are
documented in each skill and in `docs/user-config.md`.
