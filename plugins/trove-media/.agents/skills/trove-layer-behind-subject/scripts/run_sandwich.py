#!/usr/bin/env python3
"""Bootstrap an isolated renderer; never import optional packages just to show help."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from argparse import Namespace
from pathlib import Path

sys.dont_write_bytecode=True
# `python -I` and `-P` omit the script directory; siblings must still resolve.
sys.path.insert(0,str(Path(__file__).resolve().parent))

import options
import runtime
from delivery_policy import estimate_mb
from probe import probe
from timeline import Schedule, schedule


def plan(a: Namespace) -> tuple[dict, Schedule, dict]:
    for path in (a.input,a.overlay,a.custom_layer,a.style,a.occluder,a.audio_path,a.bed_gain_keys):
        if path and not path.is_file():
            raise ValueError('supply existing, regular local input files')
    info=probe(a.input)
    clock=schedule(info,a.start_time,a.end_time,a.normalize_fps)
    options.validate(a,info,clock)
    count=len(a.preview_frames or clock.active)
    pixels=info['width']*info['height']
    # Raw/refined/cache copies, PNG layer/overlay, native composites and evidence.
    estimate=pixels*(32*count+60)+(0 if a.preview_frames else a.input.stat().st_size*5)
    summary=dict(stream=info['video']['index'],audio=info['audio'] and info['audio']['index'],
                 format=info['video']['pix_fmt'],transfer=info['video']['color_transfer'],width=info['width'],
                 height=info['height'],fps=str(clock.fps),frames=len(clock.indices),first=clock.first,stop=clock.stop,
                 normalized=clock.normalized,estimatedBytes=estimate,
                 fullReason='normalized cadence' if clock.normalized else 'explicit full' if a.encode=='full' else info['smartReason'])
    if not summary['fullReason'] and options.changes_codec(a,info['video']):
        summary['fullReason']='H.264 requested for a source in another codec'
    mbps=options.delivery(a,info,clock)[1]
    if summary['fullReason'] and mbps and not a.preview_frames:
        summary.update(profile=a.profile,videoMbps=mbps,estimatedOutputMB=estimate_mb(clock.duration,mbps))
    return info,clock,summary


def main() -> int:
    a=options.parse()
    if a.dry_run:
        print(json.dumps(plan(a)[2]))
        return 0
    versions=runtime.tools()
    if a.doctor:
        print(json.dumps(versions|runtime.doctor(a)))
        return 0
    with runtime.exclusive(a.project) as lock:
        if a.setup:
            runtime.setup(a)
            print(json.dumps(versions|runtime.doctor(a)))
            return 0
        print(runtime.LICENSE,file=sys.stderr)
        versions.update(runtime.doctor(a))
        info,clock,summary=plan(a)
        if versions['freeBytes']<summary['estimatedBytes']:
            raise RuntimeError('insufficient job space: shorten the window or free space')
        if not a.preview_frames and not a.output.parent.is_dir():
            raise ValueError('create the output directory first')
        parent=a.project/'runs'
        parent.mkdir(mode=0o700,exist_ok=True)
        run=Path(tempfile.mkdtemp(dir=parent,prefix='run-'))
        for name,data in [('probe',info),('schedule',clock.manifest(info)),('runtime',versions),('plan',summary)]:
            (run/f'{name}.json').write_text(json.dumps(data,allow_nan=False),encoding='utf-8')
        print(f'Diagnostics: {run}',file=sys.stderr,flush=True)
        cmd=[a.project/'.cpu'/runtime.PYTHON,'-E','-s','-B',runtime.SCRIPTS/'pipeline.py',run,*sys.argv[1:]]
        # The pipeline inherits the lock, so a killed launcher cannot let a second run join an orphan.
        inherit=dict(pass_fds=(lock,)) if os.name!='nt' else {}
        return subprocess.run(cmd,env=dict(os.environ,npm_config_offline='true',UV_OFFLINE='1'),**inherit).returncode


if __name__=='__main__':
    try:
        sys.exit(main())
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        print(f'Layer job: {exc}. Check --doctor and references/runtime-spec.md.',file=sys.stderr)
        sys.exit(2 if isinstance(exc,ValueError) else 3)
