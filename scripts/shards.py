# SPDX-License-Identifier: MIT
"""Run one experiment as N parallel instances and merge their outputs.

  python scripts/shards.py run N OUT [--key line,bound] [--nice 5] [--resume] -- \
      python scripts/run_relax_benchmark.py BENCH {out} --bounds 3 --workers 12 ...
  python scripts/shards.py merge OUT PART... [--key line,bound]

``run`` starts N copies of the command, the K-th with ``{out}`` replaced by
OUT.shardK.jsonl, ``--shard K/N`` appended (and ``--resume`` with --resume, to continue
stopped shards) and its log in OUT.shardK.log; when all exit, it merges the parts into
OUT. ``merge`` keeps one record per key (the fields given by --key), the last one seen,
and writes them sorted by key; records without a key field keep their file order.
"""
import argparse
import json
import os
import subprocess
import sys
import time


def merge(out, parts, key_fields):
    recs, order, n = {}, [], 0
    for path in parts:
        for line in open(path):
            if not line.strip():
                continue
            r = json.loads(line)
            n += 1
            k = tuple(json.dumps(r.get(f), sort_keys=True) for f in key_fields)
            if k not in recs:
                order.append(k)
            recs[k] = r

    def sort_key(k):
        r = recs[k]
        return tuple((0, r[f]) if isinstance(r.get(f), (int, float)) else (1, str(r.get(f))) for f in key_fields)

    with open(out, 'w') as f:
        for k in sorted(order, key=sort_key):
            f.write(json.dumps(recs[k], default=str) + '\n')
    print(f'{out}: {len(recs)} records from {n} in {len(parts)} parts ({n - len(recs)} duplicates dropped)')


def main():
    argv = sys.argv[1:]
    cmd = []
    if '--' in argv:
        i = argv.index('--')
        argv, cmd = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='mode', required=True)
    r = sub.add_parser('run')
    r.add_argument('n', type=int)
    r.add_argument('out')
    r.add_argument('--key', default='line,bound')
    r.add_argument('--nice', type=int, default=5)
    r.add_argument('--resume', action='store_true')
    m = sub.add_parser('merge')
    m.add_argument('out')
    m.add_argument('parts', nargs='+')
    m.add_argument('--key', default='line,bound')
    args = ap.parse_args(argv)
    keys = args.key.split(',')
    if args.mode == 'merge':
        merge(args.out, args.parts, keys)
        return
    if not cmd or not any('{out}' in c for c in cmd):
        ap.error('give the command after --, with {out} where its output path goes')
    base = args.out[:-6] if args.out.endswith('.jsonl') else args.out
    procs, parts = [], []
    for k in range(1, args.n + 1):
        part = f'{base}.shard{k}.jsonl'
        argv_k = [c.replace('{out}', part) for c in cmd] + ['--shard', f'{k}/{args.n}']
        if args.resume:
            argv_k.append('--resume')
        log = open(f'{base}.shard{k}.log', 'a' if args.resume else 'w')
        procs.append(subprocess.Popen(['nice', '-n', str(args.nice)] + argv_k, stdout=log, stderr=subprocess.STDOUT))
        parts.append(part)
        print(f'shard {k}/{args.n}: PID {procs[-1].pid}, output {part}', flush=True)
    start = time.time()
    codes = [p.wait() for p in procs]
    print(f'all shards exited after {time.time() - start:.0f}s with codes {codes}', flush=True)
    if any(codes):
        print('not merging: a shard failed; rerun with --resume to continue it', flush=True)
        sys.exit(1)
    merge(args.out, parts, keys)


if __name__ == '__main__':
    main()
