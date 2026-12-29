"""Prepared interpreter only. Stage in private directories and link after review."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from argparse import Namespace
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import cv2

import audio
import composite
import extract_foreground
import normalize
import options
import plate
import qa
import render_layer
import smart_render
from runtime import sha
from timeline import schedule


@contextmanager
def stage(run: Path, name: str) -> Iterator[None]:
    start=time.monotonic()
    try:
        yield
    finally:
        elapsed=time.monotonic()-start
        used=sum(p.stat().st_size for p in run.rglob('*') if p.is_file())
        with (run/'stages.jsonl').open('a') as log:
            log.write(json.dumps(dict(stage=name,seconds=elapsed,bytes=used))+'\n')


def deliver(a: Namespace, run: Path, candidate: Path, report: dict) -> None:
    if report['technical']['state']!='pass' or sha(candidate)!=report['sha256']:
        raise RuntimeError('cannot publish an unverified candidate')
    # Link rather than replace: fails atomically if another process won the name.
    os.link(candidate,a.output)


def execute(a: Namespace, run: Path) -> dict:
    info=json.loads((run/'probe.json').read_text())
    clock=schedule(info,a.start_time,a.end_time,a.normalize_fps)
    options.validate(a,info,clock)
    composite.DECODE=a.decode
    slots=sorted(a.preview_frames or clock.active)
    with stage(run,'matte'):
        matte=extract_foreground.extract(a,info,clock,run,slots,normalize.reader(a.input,info,clock))
    with stage(run,'render'):
        warnings=render_layer.render(a,info,clock,run,slots)
    with stage(run,'composite'):
        warnings+=composite.compose(a,info,clock,run,slots,plate.match)
    summary=dict(inferences=len(matte['calls']),cacheHit=matte['cacheHit'],warnings=matte['warnings']+warnings)
    tracking=qa.tracking(run)
    if tracking:
        summary['tracking']=tracking
    if a.preview_frames:
        with stage(run,'preview'):
            preview=qa.preview(info,clock,run,slots)
        summary['warnings']+=preview['warnings']
        return dict(summary,preview=str(run/'qa/preview.json'))
    with stage(run,'encode'):
        encoding=smart_render.encode_video(a,info,clock,run)
    with tempfile.TemporaryDirectory(dir=a.output.parent,prefix='.layer-') as dest:
        candidate=Path(dest)/'candidate.mp4'
        with stage(run,'mux'):
            sound=audio.mux(a,info,clock,run,run/'video.mp4',candidate)
        with stage(run,'qa'):
            try:
                report=qa.review(a,info,clock,run,candidate,encoding,sound,dict(matte,warnings=summary['warnings']))
            except (ValueError,RuntimeError,subprocess.SubprocessError) as exc:
                if encoding['mode']!='smart':
                    raise
                # A final remux can still invalidate a verified video splice.
                (run/'qa').rename(run/'failed-smart-qa')
                reason=f'smart candidate failed final QA: {exc}'
                full=run/'full.mp4'
                details=composite.encode(a,info,clock,run,0,len(clock.indices),full)
                encoding=dict(schemaVersion=2,mode='full',reason=reason,first=0,stop=len(clock.indices),**details)
                (run/'encode.json').write_text(json.dumps(encoding))
                candidate=Path(dest)/'fallback.mp4'
                sound=audio.mux(a,info,clock,run,full,candidate)
                report=qa.review(a,info,clock,run,candidate,encoding,sound,dict(matte,warnings=summary['warnings']))
        if sha(a.input)!=info['sha256']:
            raise RuntimeError('input changed during render; retry with an immutable source')
        deliver(a,run,candidate,report)
    return dict(summary,output=str(a.output),report=str(run/'qa/report.json'),mode=encoding['mode'],
                reason=encoding['reason'],sampleEntry=report['video']['codec_tag_string'],
                videoMbps=encoding.get('videoMbps'),lufs=sound['lufs'],peak=sound['peak'],technical='pass',visual='unchecked',listening='unchecked',hdr='unchecked')


if __name__=='__main__':
    try:
        print(json.dumps(execute(options.parse(sys.argv[2:]),Path(sys.argv[1]))))
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError,KeyError,cv2.error) as exc:
        print(f'Render stopped: {exc}. Keep diagnostics and retry with a new output name.',file=sys.stderr)
        sys.exit(2 if isinstance(exc,ValueError) else 3)
