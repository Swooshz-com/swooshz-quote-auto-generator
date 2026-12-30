"""Install a CI job's Ubuntu packages, from the saved ones when the package server is slow.

Usage: python scripts/ci_apt_packages.py --set NAME --update-seconds N --download-seconds N
           (PACKAGE ... | --playwright BROWSER)

On 23 Dec 2026 `azure.archive.ubuntu.com`, the runners' first package server, sent
some jobs under 200 kB a second, and twelve CI runs failed on the install step's time limit
(the times are in docs/current-cicd-status.md, "Slow package servers").
A set of packages is kept in `~/.cache/ci-system-packages/NAME`, which the workflow keeps
between runs with `actions/cache`. For each set this script does the first that works:

1. Installs the saved set, asking no server, when it was fetched in this ISO week on
   this runner image for the same package names.
2. Fetches the set: `apt-get update`, then the download, each under its own time limit.
   The second and last try asks the runner's next package server first and keeps what
   the first try downloaded.
3. Installs an older saved set (at most 14 days old), with a warning on the run. Every
   set of the job then moves out of the folder the workflow keeps: saved as this week's,
   the old packages would make every later job of the week fetch again.

It fails when none does, and a failed install always fails: only a fetch is tried again.

Ubuntu's signature is checked when a set is fetched: apt checks it on the package lists,
and every file must match its SHA-256 there. When a saved set is installed, the signature
is not checked again. Every file must match the SHA-256 list saved beside it, which shows
that the files are whole, and apt must say, with no package server to ask, that the set is
complete for this machine. Anything else is named in the log and fetched afresh. This is
safe because only runs on main can save what other runs read: what a pull request saves,
only that pull request reads. `--playwright` takes the package names from the installed Playwright version.

Runs on the ubuntu-24.04 runner as its own user, who may use sudo. Standard library only.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


OLDEST = timedelta(days=14)
PACKAGE = re.compile(r'[a-z0-9][a-z0-9+.-]+')
# One file of `apt-get install --print-uris`: 'URI' FILE SIZE HASH, with the hash from the signed lists.
WANTED = re.compile(r"'[^']+' ([\w.+~%-]+\.deb) \d+ SHA256:([0-9a-f]{64})")
MIRROR = re.compile(r'(\S+)\s+priority:(\d+)')
INSTALL = ['install', '-y', '--no-install-recommends']
# apt then knows only the installed packages and the files it is given.
NO_SERVER = ['-o', 'Dir::Etc::SourceList=/dev/null', '-o', 'Dir::Etc::SourceParts=/dev/null']


class Unusable(Exception):
    """Why a saved set, or one try at the package server, cannot be used."""


def say(text):
    print(text, flush=True)


def matches(path, digest):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest() == digest


class SavedSet:
    """One set of package files with a list of what they are: `set.json` and the files it names."""

    def __init__(self, folder, names, image):
        self.folder, self.names, self.image = folder, sorted(names), image

    def read(self):
        """(package files, when they were fetched, whether on this image), each file checked."""
        try:
            data = json.loads((self.folder / 'set.json').read_text(encoding='utf-8'))
            names, image, files = data['names'], data['image'], data['files']
            fetched = datetime.fromisoformat(data['fetched'])
            paths = []
            for name, digest in files:
                path = self.folder / Path(name).name
                if not matches(path, digest):
                    raise Unusable(f'{name} is damaged')
                paths.append(path)
            age = datetime.now(timezone.utc) - fetched
        except FileNotFoundError as error:
            raise Unusable(f'{Path(error.filename).name} is missing') from error
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise Unusable(f'its list cannot be read ({type(error).__name__})') from error
        if names != self.names:
            raise Unusable('it was fetched for other package names')
        if not timedelta(0) <= age <= OLDEST:
            raise Unusable(f'it was fetched on {fetched:%d %b %Y}, over {OLDEST.days} days ago')
        return paths, fetched, image == self.image

    def replace(self, wanted, archives):
        """Keep exactly the wanted files, each checked against its hash from the signed lists."""
        fresh = self.folder.with_name(self.folder.name + '.new')
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        files = []
        for name, digest in wanted:
            # apt writes a version's colon as %3a, and reads a % in a file name as the start of a code.
            kept = name.replace('%', '_')
            shutil.copyfile(archives / name, fresh / kept)
            files.append([kept, digest])
        data = {'names': self.names, 'image': self.image, 'files': files,
                'fetched': datetime.now(timezone.utc).isoformat(timespec='seconds')}
        (fresh / 'set.json').write_text(json.dumps(data, indent=1), encoding='utf-8')
        SavedSet(fresh, self.names, self.image).read()
        shutil.rmtree(self.folder, ignore_errors=True)
        fresh.rename(self.folder)
        return self.read()[0]


class PackageServer:
    """The runner's Ubuntu servers, through apt-get."""

    def __init__(self, names, update_seconds, download_seconds, mirrors, archives):
        self.names, self.mirrors, self.archives = names, mirrors, archives
        self.update_seconds, self.download_seconds = update_seconds, download_seconds

    def limited(self, seconds, *arguments):
        """Run apt-get as root and stop it, for certain, once its time is up."""
        code = subprocess.run(['sudo', 'timeout', '--kill-after=10', str(seconds), 'apt-get', *arguments]).returncode
        if code:
            slow = f'took over {seconds} seconds' if code in (124, 137) else f'failed with exit code {code}'
            raise Unusable(f'apt-get {arguments[0]} {slow}')

    def fetch(self):
        """Download the set; [(file name, SHA-256)] from the signed lists."""
        # Without Error-Mode, apt-get update calls it a success when a server did not answer.
        self.limited(self.update_seconds, 'update', '-o', 'APT::Update::Error-Mode=any')
        with tempfile.TemporaryDirectory() as empty:
            # An empty archive folder, or apt leaves out what an earlier try downloaded.
            (Path(empty) / 'partial').mkdir()
            result = subprocess.run(
                # Without ForceHash, apt prints the weak MD5 hash here.
                ['apt-get', *INSTALL, '--print-uris', '-o', 'Acquire::ForceHash=SHA256',
                 '-o', f'Dir::Cache::Archives={empty}', *self.names],
                stdout=subprocess.PIPE, text=True)
        lines = [line for line in result.stdout.splitlines() if line.startswith("'")]
        if result.returncode:
            raise Unusable('apt-get cannot name the packages to download')
        wanted = []
        for line in lines:
            match = WANTED.fullmatch(line)
            if not match:
                raise Unusable(f'apt-get names a download in a way this script cannot read: {line}')
            wanted.append(match.groups())
        self.limited(self.download_seconds, *INSTALL, '--download-only', *self.names)
        return wanted

    def ask_the_next_server_first(self):
        """Put the runner's first package server last in its list."""
        lines = self.mirrors.read_text(encoding='utf-8').splitlines() if self.mirrors.is_file() else []
        servers = sorted((int(match[2]), match[1]) for match in map(MIRROR.fullmatch, lines) if match)
        if len(servers) < 2 or len(servers) != len(lines):
            say('This runner lists no second package server. Asking the same one again.')
            return
        order = servers[1:] + servers[:1]
        text = ''.join(f'{server}\tpriority:{place}\n' for place, (_, server) in enumerate(order, 1))
        subprocess.run(['sudo', 'tee', str(self.mirrors)], input=text, text=True, check=True,
                       stdout=subprocess.DEVNULL)
        say(f'Asking {order[0][1]} first now.')


def playwright_packages(browser):
    """The packages the installed Playwright gives apt-get for this browser.

    `install-deps --dry-run` prints only what is missing, but it runs `apt-get install -s`
    with every name, so a stand-in apt-get writes down what it is given.
    """
    with tempfile.TemporaryDirectory() as folder:
        stand_in, given = Path(folder) / 'apt-get', Path(folder) / 'given'
        stand_in.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{given}"\n', encoding='utf-8', newline='\n')
        stand_in.chmod(0o755)
        subprocess.run(['npx', 'playwright', 'install-deps', '--dry-run', browser], check=True,
                       stdout=subprocess.DEVNULL,
                       env={**os.environ, 'PATH': f'{folder}{os.pathsep}{os.environ["PATH"]}'})
        words = given.read_text(encoding='utf-8').split() if given.exists() else []
    if words[:3] != ['install', '-s', '--no-install-recommends'] or not words[3:]:
        raise SystemExit('Playwright no longer gives apt-get its package names this way. Update playwright_packages.')
    return words[3:]


def complete(paths, names):
    """Whether apt, with no server to ask, can install the files on this machine."""
    command = ['apt-get', *INSTALL, '--simulate', *NO_SERVER, *map(str, paths), *names]
    return subprocess.run(command, stdout=subprocess.DEVNULL).returncode == 0


def install(paths, names):
    # No time limit: it asks no server, and stopping it would leave packages half installed.
    return subprocess.run(['sudo', 'apt-get', *INSTALL, *NO_SERVER, *map(str, paths), *names]).returncode


def provide(saved, server, names, not_kept):
    """Install the set the first way that works; the exit code of the install, or 1."""
    older = None
    try:
        paths, fetched, same_image = saved.read()
        if not complete(paths, names):
            raise Unusable('it is not complete for this runner')
        if same_image and fetched.isocalendar()[:2] == datetime.now(timezone.utc).isocalendar()[:2]:
            say(f'Installing the packages fetched on {fetched:%d %b %Y %H:%M} UTC. No package server is asked.')
            return install(paths, names)
        older = paths, fetched
        say(f'The saved packages are from {fetched:%d %b %Y}, an earlier week or runner image. Fetching afresh.')
    except Unusable as reason:
        say(f'No saved packages to use: {reason}. Fetching afresh.')
    for last_try in (False, True):
        try:
            paths = saved.replace(server.fetch(), server.archives)
        except Unusable as reason:
            say(f'The package server was no use: {reason}.')
            if not last_try:
                server.ask_the_next_server_first()
            continue
        return install(paths, names)
    if older:
        paths, fetched = older
        say(f'::warning::The package servers were too slow or down. Installing the older packages '
            f'fetched on {fetched:%d %b %Y %H:%M} UTC.')
        code = install(paths, names)
        # Moved, not deleted: a later step of this job may need its own older set.
        if saved.folder.parent != not_kept:
            saved.folder.parent.rename(not_kept)
        return code
    say('::error::The package servers were too slow or down, and there are no saved packages to use.')
    return 1


def main():
    parser = argparse.ArgumentParser(description='Install Ubuntu packages, from the saved ones when the server is slow.')
    parser.add_argument('--set', required=True, choices=('libreoffice', 'playwright'))
    parser.add_argument('--update-seconds', type=int, required=True)
    parser.add_argument('--download-seconds', type=int, required=True)
    parser.add_argument('--playwright', metavar='BROWSER')
    parser.add_argument('--mirrors', type=Path, default=Path('/etc/apt/apt-mirrors.txt'))
    parser.add_argument('--archives', type=Path, default=Path('/var/cache/apt/archives'))
    parser.add_argument('packages', nargs='*')
    options = parser.parse_args()
    if bool(options.packages) == bool(options.playwright):
        parser.error('give package names or --playwright, not both')
    names = options.packages or playwright_packages(options.playwright)
    if not all(map(PACKAGE.fullmatch, names)):
        parser.error('a package name is not one apt can have')
    kept = Path.home() / '.cache/ci-system-packages'
    not_kept = kept.with_name('ci-system-packages-not-kept')  # An earlier step of this job moved the sets here.
    saved = SavedSet((not_kept if not_kept.exists() else kept) / options.set, names, os.environ.get('ImageVersion', ''))
    server = PackageServer(names, options.update_seconds, options.download_seconds, options.mirrors, options.archives)
    return provide(saved, server, names, not_kept)


if __name__ == '__main__':
    sys.exit(main())
