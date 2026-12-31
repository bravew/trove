import argparse
import json
from pathlib import Path

from roughcut.common import Job, ensure_within, write_json

from .filmplan import build_plan


def main() -> None:
    parser = argparse.ArgumentParser(description='Prepare a Trove film for OpenFilm')
    parser.add_argument('--job', type=Path, required=True)
    parser.add_argument('--project', type=Path)
    parser.add_argument('--full', action='store_true', help='Include the full plan in stdout')
    args = parser.parse_args()
    job = Job(args.job)
    path = ensure_within(job.directory, job.directory / 'openfilm' / 'plan.json')
    plan = build_plan(job, args.project)
    write_json(path, plan)
    result = {'path': str(path)}
    if args.full:
        result['plan'] = plan
    print(json.dumps(result))


if __name__ == '__main__':
    main()
