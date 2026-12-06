#!/usr/bin/env python3
"""Pre-publish safety check for any git repository: what would go public must carry no personal data, secrets or private files.

Run from the repository root (stdlib only, works on Windows, macOS, Linux):
    python publish_check.py            # tracked files + author/committer of every commit on this branch
    python publish_check.py --private ~/.agents/skills/repo-safety/private-patterns.txt

Exit code 0 = safe to publish, 1 = something to fix (each hit printed as file:line: reason).
Personal words (your real names, mails, server IPs) live only in the local --private file, never in a repository.
Per-repository exceptions: `.publishcheckignore` in the repo root, one glob per line (vendored libraries, minified bundles).
"""
import argparse, fnmatch, os, re, subprocess, sys
from pathlib import Path

SAFE_MAIL = re.compile(r'(users\.noreply\.github\.com|noreply@[\w.-]+|@(example|test|invalid|localhost)\b|\.(example|test|invalid|local)\b|@example\.(com|org|net))', re.I)
MAIL = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b')
RULES = [  # (reason, pattern) on text of tracked files
    ('home folder path', re.compile(r'(/Users/(?!Shared/|<|\$|\{|username|user/|me/|you/|name/)[A-Za-z][\w.-]+/|/home/(?!<|\$|\{|user/|runner/|username/)[a-z][\w.-]+/|[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}(?!Public|Default|<|%|\$|\{|username|user\b)[A-Za-z][\w.-]+)')),
    ('private key', re.compile(r'-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY')),
    ('OpenAI/Anthropic key', re.compile(r'\bsk-(ant-|proj-)?[A-Za-z0-9_-]{32,}')),
    ('GitHub token', re.compile(r'\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}')),
    ('Google API key', re.compile(r'\bAIza[0-9A-Za-z_-]{35}\b')),
    ('AWS key', re.compile(r'\bAKIA[0-9A-Z]{16}\b')),
    ('Slack/Telegram token', re.compile(r'\bxox[abpr]-[A-Za-z0-9-]{10,}|\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b')),
    ('Stripe live key', re.compile(r'\b(sk|rk)_live_[A-Za-z0-9]{20,}')),
]
BAD_FILES = re.compile(r'(^|/)(\.env(\.(?!example|sample|template)[\w.-]+)?|secrets?\.(json|ya?ml|toml)|credentials?\.json|id_(rsa|ed25519|ecdsa)|.*\.(pem|key|p12|pfx|keystore|sqlite3?|db|gguf|safetensors|bin|ckpt)|\.npmrc|\.pypirc|\.netrc)$', re.I)
BIG = 10 * 1024 * 1024  # GitHub warns at 50 MB; anything over 10 MB in a public repo is almost always a mistake


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, check=True).stdout


def ignored(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--private', help='local file with personal words, one per line (never commit it)')
    ap.add_argument('--all-branches', action='store_true', help='also check local branches that are not pushed yet')
    a = ap.parse_args()
    root = Path(git('rev-parse', '--show-toplevel').decode().strip())
    os.chdir(root)
    globs = [l.strip() for l in (root / '.publishcheckignore').read_text(encoding='utf-8').splitlines() if l.strip() and not l.startswith('#')] if (root / '.publishcheckignore').exists() else []
    private = []
    if a.private and Path(a.private).expanduser().exists():
        private = [l.strip() for l in Path(a.private).expanduser().read_text(encoding='utf-8').splitlines() if l.strip() and not l.startswith('#')]
    hits = []
    # 1. Who signs the commits: a real mail in public history cannot be taken back without a rewrite.
    for line in git('log', *(['--all'] if a.all_branches else ['HEAD']), '--format=%h %ae %ce').decode('utf-8', 'replace').splitlines():
        sha, *mails = line.split()
        hits += [f'commit {sha}: personal e-mail in author/committer ({m})' for m in set(mails) if not SAFE_MAIL.search(m)]
    # 2. What is in the files.
    for path in git('ls-files', '-z').decode('utf-8', 'replace').split('\0'):
        if not path or not Path(path).is_file():
            continue
        if BAD_FILES.search(path):
            hits.append(f'{path}: private file type must not be published')
        if Path(path).stat().st_size > BIG:
            hits.append(f'{path}: larger than 10 MB')
        data = Path(path).read_bytes()
        for word in private:  # personal words are checked in every file, binary too (EXIF, PDF metadata)
            if word.lower().encode() in data.lower():
                hits.append(f'{path}: contains a private word from --private list')
        if b'\0' in data[:8000] or ignored(path, globs):
            continue
        for n, text in enumerate(data.decode('utf-8', 'replace').splitlines(), 1):
            if len(text) > 4000:  # minified line: secrets would still match, mails/paths are noise
                text = text[:4000]
            for reason, rx in RULES:
                if rx.search(text):
                    hits.append(f'{path}:{n}: {reason}')
            for m in MAIL.finditer(text):
                if not SAFE_MAIL.search(m.group()) and not m.group().lower().endswith(('.png', '.jpg', '.svg', '.webp', '.js', '.css')):
                    hits.append(f'{path}:{n}: e-mail {m.group()}')
    for h in hits:
        print(h)
    print(f'publish-check: {"OK, nothing private found" if not hits else f"{len(hits)} problem(s)"}' + ('' if private else ' (no --private list: personal words not checked)'))
    return 1 if hits else 0


if __name__ == '__main__':
    sys.exit(main())
