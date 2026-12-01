"""Replay the raw record with independent proof, chronology and ledger checks."""

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path


MS = 1_000_000


def check(row, key, expression):
    if not expression:
        raise ValueError(f"{row['trial']} violated {key}")


def proof(task):
    return hashlib.pbkdf2_hmac('sha256', bytes.fromhex(task['key']), bytes.fromhex(task['salt']),
                              task['rounds'], 32).hex()


def verify_row(row, expected, arms, offsets, checksums):
    block, position, level, arm_name, jobs = expected
    offer, hold, expiry, fault = arms[arm_name]
    check(row, 'manifest assignment', (row['block'], row['position'], row['level'], row['arm'], row['trial']) ==
          (block, position, level, arm_name, f'{block:02d}-{position:02d}'))
    origin = row['origin_ns']
    deadline = None if expiry is None else origin + expiry * MS
    owner_deadline = origin + offsets['owner_deadline'] * MS
    check(row, 'local deadlines', row['deadline_ns'] == deadline and row['owner_deadline_ns'] == owner_deadline)
    check(row, 'CPU times', row['authority_cpu_ns'] >= 0 and row['policy_cpu_ns'] >= 0)
    token = jobs['target']['salt']
    names = ['offer_fallback', 'owner']
    if offer != 'late':
        names.append('offer_early')
    if fault != 'missing_notice':
        names.append('notice')
    if 'blocker' in jobs:
        names.append('blocker')
    expected_at = {'offer_early': hold + offsets['early'], 'offer_fallback': hold + offsets['fallback'],
                   **{k: offsets[k] for k in ('notice', 'owner', 'blocker')}}
    notices = row['offers_and_notices']
    check(row, 'offer/notice order and completeness', [item['type'] for item in notices] ==
          sorted(names, key=lambda kind: expected_at[kind]))
    by_event = {}
    for item in notices:
        kind = item['type']
        by_event[kind] = item
        check(row, kind + ' chronology', origin + expected_at[kind] * MS == item['due_ns'] <=
              item['sent_ns'] <= item['recv_ns'])
        payload = {key: value for key, value in item.items() if key not in {'sent_ns', 'recv_ns', 'frame_bytes'}}
        check(row, kind + ' encoded frame length', len(json.dumps([item['sent_ns'], payload],
              separators=(',', ':')).encode('ascii')) == item['frame_bytes'])
        if kind.startswith('offer'):
            publish_offset = offsets['early'] if kind == 'offer_early' else offsets['fallback']
            check(row, kind + ' contents', item['version'] == 1 and item['actionable'] ==
                  int(kind != 'offer_early' or offer == 'early') and
                  item['published_for_ns'] == origin + publish_offset * MS)
        if kind == 'notice':
            check(row, 'notice token', item['token'] == token)
    state = row['state_changes']
    if fault not in {'stale', 'revoked'}:
        check(row, 'state unchanged', not state)
    else:
        due = origin + offsets['state_change'] * MS
        check(row, 'state change', len(state) == 1 and due <= state[0]['applied_ns'] and
              state[0]['version'] == (2 if fault == 'stale' else 1) and
              state[0]['authorized'] == (fault != 'revoked'))
    dispatches = row['dispatches']
    check(row, 'dispatch count', len(dispatches) == len(jobs) - int(fault in {'missing_notice', 'client_expiry'}))
    dispatch_by_job = {item['job']: item for item in dispatches}
    expected_roles = set(jobs)
    if fault in {'missing_notice', 'client_expiry'}:
        expected_roles.remove('target')
    check(row, 'dispatch identities', set(dispatch_by_job) == expected_roles)
    if fault == 'missing_notice':
        check(row, 'no target qualification without notice', row['qualification_ns'] is None)
    else:
        quote = by_event['offer_early' if offer == 'early' else 'offer_fallback']
        qualified = row['qualification_ns']
        check(row, 'qualification before dispatch', qualified >= max(quote['recv_ns'], by_event['notice']['recv_ns']))
        if fault == 'client_expiry':
            check(row, 'client avoids known expiry', qualified >= deadline)
        else:
            check(row, 'causal target send', qualified <= dispatch_by_job['target']['sent_ns'])
    for role, item in dispatch_by_job.items():
        body = {'type': 'job', 'trial': row['trial'], 'job': role, 'key': jobs[role]['key'],
                'salt': jobs[role]['salt'], 'rounds': jobs[role]['rounds'], 'version': item['version'],
                'token': item['token'], 'fault': item['fault']}
        check(row, 'dispatch bytes', item['frame_bytes'] == len(json.dumps([item['sent_ns'], body],
              separators=(',', ':')).encode('ascii')))
        if role == 'target':
            check(row, 'target dispatch version and token', item['version'] == 1 and item['token'] == token)
            check(row, 'isolated fault', item['fault'] == (fault if fault in {'bad_digest', 'duplicate'} else 'valid'))
        else:
            check(row, 'owner dispatch chronology and credential', by_event[role]['recv_ns'] <= item['sent_ns'] and
                  (item['version'], item['token'], item['fault']) == (0, '', 'valid'))
    results = row['results']
    result_keys = [(item['job'], item['copy']) for item in results]
    positive_keys = [(role, 0) for role in expected_roles] + ([('target', 1)] if fault == 'duplicate' else [])
    check(row, 'every incomplete or extra result detected', sorted(result_keys) == sorted(positive_keys))
    check(row, 'single-worker FIFO', [item['job'] for item in results if item['copy'] == 0] ==
          [item['job'] for item in dispatches])
    check(row, 'no work overlap', all(a['work_end_ns'] <= b['work_start_ns'] for a, b in
          zip([item for item in results if item['copy'] == 0], [item for item in results if item['copy'] == 0][1:])))
    commits = 0
    previous_end = 0
    primary_target = None
    for item in results:
        role = item['job']
        dispatch = dispatch_by_job[role]
        check(row, 'copy and credential correspond to dispatched request', item['trial'] == row['trial'] and
              item['version'] == dispatch['version'] and item['token'] == dispatch['token'] and
              item['rounds'] == jobs[role]['rounds'])
        path = item['dispatch']
        check(row, 'worker dispatch observation', path['sent_ns'] == dispatch['sent_ns'] and
              path['frame_bytes'] == dispatch['frame_bytes'])
        check(row, 'causal compute and receipt/commit order', path['sent_ns'] <= path['recv_ns'] <=
              item['work_start_ns'] <= item['work_end_ns'] <= item['sent_ns'] <= item['recv_ns'] <=
              item['check_start_ns'] <= item['check_ns'] <= item['ledger_done_ns'] <= row['closed_ns'] and
              item['work_cpu_ns'] >= 0 and previous_end <= item['recv_ns'])
        previous_end = item['ledger_done_ns']
        result_fields = ('type', 'trial', 'job', 'version', 'token', 'digest', 'work_start_ns', 'work_end_ns',
                         'work_cpu_ns', 'dispatch', 'copy', 'rounds')
        check(row, 'result bytes', item['frame_bytes'] == len(json.dumps([item['sent_ns'],
              {key: item[key] for key in result_fields}], separators=(',', ':')).encode('ascii')))
        correct = checksums[role]
        check(row, 'manifest proof recomputation', correct == jobs[role]['digest'])
        reported = item['digest']
        if fault == 'bad_digest' and role == 'target':
            check(row, 'single-digit digest corruption', correct[0] != reported[0] and correct[1:] == reported[1:])
        else:
            check(row, 'computed proof', correct == reported)
        if role == 'target' and item['copy'] == 0:
            primary_target = item
        if item['copy'] == 1:
            check(row, 'duplicate result identical to first', primary_target is not None and all(
                primary_target[key] == item[key] for key in result_fields if key != 'copy'))
        change = state and state[0]['applied_ns'] <= item['check_start_ns']
        version = 2 if change and fault == 'stale' else 1
        authorized = not (change and fault == 'revoked')
        check(row, 'authority state observed at adjudication',
              item['eligible_version'] == version and item['authorized'] == authorized)
        if role != 'target':
            expected_status = 'owner_late' if role == 'owner' and item['check_ns'] >= owner_deadline else 'owner_on_time'
        elif reported != correct:
            expected_status = 'bad_digest'
        elif item['version'] != version:
            expected_status = 'stale'
        elif not authorized or item['token'] != token:
            expected_status = 'unauthorized'
        elif commits:
            expected_status = 'duplicate'
        elif deadline is not None and item['ledger_done_ns'] >= deadline:
            expected_status = 'expired'
        else:
            expected_status = 'committed'
        check(row, 'independent ledger verdict', item['status'] == expected_status)
        commits += int(expected_status == 'committed')
    check(row, 'closed stamp', all(item['sent_ns'] <= row['closed_ns'] for item in notices))


def percentile(values, p):
    ordered = sorted(values)
    index = p * (len(ordered) - 1)
    left, right = math.floor(index), math.ceil(index)
    return ordered[left] + (ordered[right] - ordered[left]) * (index - left)


def summarize(row):
    all_jobs = [x for x in row['results'] if x['copy'] == 0]
    target = next((x for x in all_jobs if x['job'] == 'target'), None)
    owner = next(x for x in all_jobs if x['job'] == 'owner')
    offer_frames = [x for x in row['offers_and_notices'] if x['type'].startswith('offer')]
    all_frames = row['offers_and_notices'] + row['dispatches'] + row['results']
    return {'block': row['block'], 'position': row['position'], 'level': row['level'], 'arm': row['arm'],
            'admitted': int(target is not None), 'committed': int(target is not None and target['status'] == 'committed'),
            'target_verdict': target['status'] if target is not None else 'not_dispatched',
            'denied_after_execution': int(target is not None and target['status'] != 'committed'),
            'owner_on_time': int(owner['status'] == 'owner_on_time'), 'jobs_executed': len(all_jobs),
            'owner_release_to_ledger_ms': (owner['ledger_done_ns'] - row['origin_ns']) / MS - 52,
            'owner_worker_receive_ms': (owner['dispatch']['recv_ns'] - owner['dispatch']['sent_ns']) / MS,
            'target_work_ms': (target['work_end_ns'] - target['work_start_ns']) / MS if target else None,
            'target_worker_receive_ms': (target['dispatch']['recv_ns'] - target['dispatch']['sent_ns']) / MS if target else None,
            'target_worker_to_ledger_ms': (target['ledger_done_ns'] - target['sent_ns']) / MS if target else None,
            'target_origin_to_ledger_ms': (target['ledger_done_ns'] - row['origin_ns']) / MS if target else None,
            'target_cpu_ms': target['work_cpu_ns'] / MS if target else 0,
            'denied_target_cpu_ms': target['work_cpu_ns'] / MS if target and target['status'] != 'committed' else 0,
            'all_jobs_cpu_ms': sum(x['work_cpu_ns'] for x in all_jobs) / MS,
            'authority_cpu_ms': row['authority_cpu_ns'] / MS,
            'policy_cpu_ms': row['policy_cpu_ns'] / MS,
            'offer_send_to_receive_ms': max((x['recv_ns'] - x['sent_ns']) / MS for x in offer_frames),
            'offer_scheduled_send_error_ms': max((x['sent_ns'] - x['due_ns']) / MS for x in offer_frames),
            'trial_ms': (row['closed_ns'] - row['origin_ns']) / MS,
            'offers': len(offer_frames), 'offer_bytes': sum(x['frame_bytes'] for x in offer_frames),
            'protocol_frames': len(all_frames), 'protocol_bytes': sum(x['frame_bytes'] for x in all_frames)}


def export(path, rows):
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def aggregate(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['arm'], row['level']].append(row)
        grouped[row['arm'], 'all'].append(row)
    output = []
    for (arm, level), cell in sorted(grouped.items()):
        status = Counter(row['target_verdict'] for row in cell)
        record = {'arm': arm, 'level': level, 'trials': len(cell), 'commits': status['committed'],
                  'expired': status['expired'], 'stale': status['stale'], 'unauthorized': status['unauthorized'],
                  'bad_digest': status['bad_digest'], 'not_dispatched': status['not_dispatched'],
                  'owner_on_time': sum(row['owner_on_time'] for row in cell),
                  'jobs_per_active_trial_s': sum(row['jobs_executed'] for row in cell) /
                  (sum(row['trial_ms'] for row in cell) / 1000)}
        for field, first in cell[0].items():
            if field in {'block', 'position', 'level', 'arm', 'target_verdict'}:
                continue
            values = [row[field] for row in cell if row[field] is not None]
            if field in {'target_work_ms', 'target_worker_receive_ms', 'target_worker_to_ledger_ms',
                         'offer_send_to_receive_ms', 'offer_scheduled_send_error_ms', 'owner_worker_receive_ms'}:
                record[field + '_p50'] = statistics.median(values) if values else None
                record[field + '_p95'] = percentile(values, .95) if values else None
            else:
                record[field + '_mean'] = statistics.mean(values) if values else None
        output.append(record)
    return output


CONTRASTS = [('held_early', 'held_late'), ('held_early', 'held_sham'),
             ('native_early', 'native_late'), ('unlimited_early', 'unlimited_late'),
             ('unlimited_late', 'held_late'), ('native_late', 'held_late'),
             ('held_early', 'held_late_precheck'), ('held_late_precheck', 'held_late')]


def paired(rows):
    rng = random.Random(806253)
    indexed = {(r['block'], r['level'], r['arm']): r for r in rows}
    blocks = sorted({r['block'] for r in rows})
    levels = sorted({r['level'] for r in rows})
    resamples = [rng.choices(blocks, k=len(blocks)) for _ in range(4_000)]
    output = []
    for a, b in CONTRASTS:
        for scope in ['all', *levels]:
            subset = levels if scope == 'all' else [scope]
            for metric in ('committed', 'owner_on_time', 'owner_release_to_ledger_ms', 'denied_target_cpu_ms',
                           'offers', 'offer_bytes', 'authority_cpu_ms', 'policy_cpu_ms'):
                differences = {block: statistics.mean(indexed[block, level, a][metric] -
                               indexed[block, level, b][metric] for level in subset) for block in blocks}
                estimates = [sum(differences[block] for block in draw) / len(blocks) for draw in resamples]
                mismatches = sum(any(indexed[block, level, a][metric] != indexed[block, level, b][metric]
                                 for level in subset) for block in blocks)
                output.append({'first': a, 'second': b, 'level': scope, 'metric': metric,
                               'blocks': len(blocks), 'mean_diff': statistics.mean(differences.values()),
                               'lo95': percentile(estimates, .025), 'hi95': percentile(estimates, .975),
                               'differing_blocks': mismatches, 'degenerate': len(set(differences.values())) == 1,
                               'mismatch_rate_upper95_given_zero': (1 - .05 ** (1 / len(blocks))) if not mismatches else ''})
    return output


def readiness(rows):
    """Rescore one frozen physical trace per timing; no behavior changes or reruns."""
    relevant = (('native_early', 'native_late'), ('unlimited_early', 'unlimited_late'))
    lookup = {(r['block'], r['level'], r['arm']): r['target_origin_to_ledger_ms'] for r in rows}
    blocks = sorted({row['block'] for row in rows})
    levels = sorted({row['level'] for row in rows})
    rng = random.Random(806254)
    draws = [rng.choices(range(len(blocks)), k=len(blocks)) for _ in range(4_000)]
    output = []
    for early, late in relevant:
        for scope in ['all', *levels]:
            subset = levels if scope == 'all' else [scope]
            for deadline in range(40, 141, 10):
                early_ready = [sum(lookup[b, level, early] < deadline for level in subset) for b in blocks]
                late_ready = [sum(lookup[b, level, late] < deadline for level in subset) for b in blocks]
                delta = [e - l for e, l in zip(early_ready, late_ready)]
                denominator = len(blocks) * len(subset)
                estimates = [sum(delta[index] for index in draw) / denominator for draw in draws]
                output.append({'early': early, 'late': late, 'level': scope, 'deadline_ms': deadline,
                               'trials_per_arm': denominator, 'early_ready': sum(early_ready),
                               'late_ready': sum(late_ready), 'delta_rate': sum(delta) / denominator,
                               'lo95': percentile(estimates, .025), 'hi95': percentile(estimates, .975)})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('results', type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    host = json.loads((args.results / 'host.json').read_text(encoding='utf-8'))
    rows = [json.loads(line) for line in (args.results / 'trials.jsonl').read_text(encoding='utf-8').splitlines()]
    assert hashlib.sha256(args.manifest.read_bytes()).hexdigest() == host['manifest_sha256']
    assert [s['block'] for s in host['sessions']] == [b['block'] for b in manifest['blocks']]
    assert len({s['worker_pid'] for s in host['sessions']}) == len(host['sessions'])
    assert len({s['authority_pid'] for s in host['sessions']}) == len(host['sessions'])
    expected = []
    digests = {}
    for block in manifest['blocks']:
        for level, jobs in block['workloads'].items():
            digests[block['block'], level] = {role: proof(task) for role, task in jobs.items()}
        for position, (level, arm) in enumerate(block['order']):
            expected.append((block['block'], position, level, arm, block['workloads'][level]))
    for row, trial in zip(rows, expected, strict=True):
        verify_row(row, trial, manifest['arms'], manifest['offsets_ms'], digests[trial[0], trial[2]])
    for a, b in zip(rows, rows[1:]):
        check(b, 'serial trial boundaries', b['origin_ns'] > a['closed_ns'])
    metrics = [summarize(row) for row in rows]
    export(args.results / 'trial_metrics.csv', metrics)
    export(args.results / 'arm_metrics.csv', aggregate(metrics))
    export(args.results / 'paired_intervals.csv', paired(metrics))
    export(args.results / 'readiness_sweep.csv', readiness(metrics))
    verification = {'verified_trials': len(rows), 'verified_blocks': len(host['sessions']),
                    'verified_result_frames': sum(len(row['results']) for row in rows),
                    'independent_workload_proofs': sum(len(d) for d in digests.values()),
                    'results_sha256': hashlib.sha256((args.results / 'trials.jsonl').read_bytes()).hexdigest(),
                    'trial_protocol_invariants': 'pass',
                    'session_wall_s': sum(s['runtime_s'] for s in host['sessions']),
                    'bootstrap_draws': 4000, 'resampling_unit': 'fresh process session block'}
    (args.results / 'verification.json').write_text(json.dumps(verification, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(verification))


if __name__ == '__main__':
    main()
