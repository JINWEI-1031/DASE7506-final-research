"""Build the prospective single-host CPU trial manifest; no timings are read."""

import hashlib
import json
import random
from pathlib import Path


SEED = 75063121
BLOCKS = 32
ARMS = {
    'native_early': ['early', 0, 75, 'valid'],
    'native_late': ['late', 0, 75, 'valid'],
    'held_early': ['early', 40, 75, 'valid'],
    'held_late': ['late', 40, 75, 'valid'],
    'held_sham': ['sham', 40, 75, 'valid'],
    'held_late_precheck': ['late', 40, 75, 'client_expiry'],
    'unlimited_early': ['early', 40, None, 'valid'],
    'unlimited_late': ['late', 40, None, 'valid'],
    'stale': ['early', 40, 75, 'stale'],
    'revoked': ['early', 40, 75, 'revoked'],
    'missing_notice': ['early', 40, 75, 'missing_notice'],
    'bad_digest': ['early', 40, 75, 'bad_digest'],
    'duplicate': ['early', 40, 75, 'duplicate'],
}
LEVELS = {'short': (6500, 0), 'standard': (13000, 0), 'busy': (13000, 20000)}
OFFSETS_MS = {'early': 5, 'fallback': 45, 'notice': 18, 'state_change': 30,
              'blocker': 34, 'owner': 52, 'owner_deadline': 83}


def job(rng, rounds, role):
    key = rng.randbytes(16).hex()
    salt = rng.randbytes(16).hex()
    proof = hashlib.pbkdf2_hmac('sha256', bytes.fromhex(key), bytes.fromhex(salt), rounds).hex()
    return {'name': role, 'key': key, 'salt': salt, 'rounds': rounds, 'digest': proof}


def build(block_count):
    rng = random.Random(SEED + int(block_count != BLOCKS))
    blocks = []
    for block in range(block_count):
        workloads = {}
        for level, (target_rounds, blocker_rounds) in LEVELS.items():
            jobs = {'target': job(rng, target_rounds, 'target'), 'owner': job(rng, 9000, 'owner')}
            if blocker_rounds:
                jobs['blocker'] = job(rng, blocker_rounds, 'blocker')
            workloads[level] = jobs
        order = [[level, arm] for level in LEVELS for arm in ARMS]
        rng.shuffle(order)
        blocks.append({'block': block, 'workloads': workloads, 'order': order})
    return {'version': 1, 'seed': SEED, 'arm_columns': ['offer', 'hold_ms', 'expiry_ms', 'fault'],
            'arms': ARMS, 'offsets_ms': OFFSETS_MS, 'blocks': blocks}


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--pilot', action='store_true')
    args = parser.parse_args()
    args.output.write_text(json.dumps(build(2 if args.pilot else BLOCKS), indent=2) + '\n', encoding='utf-8')
