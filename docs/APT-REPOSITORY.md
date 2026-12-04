# Localzet APT repository

## Current status

`packaging/apt/build_repo.py` builds and verifies a signed Debian repository
tree from Localzet `.deb` files. It is local publishing tooling, not a deployed
service: the OS image does not enable a Localzet source, no production signing
key is stored here, and no server is modified by this tool.

The focused tests exercise real `gpg`, `gpgv`, `dpkg-deb`, and `apt-get`
operations. They verify an `Architecture: all` package via a local `file:`
source, tamper rejection, retained previous publication, and refusal of
ambiguous signing key selectors. Repository metadata expires after 30 days;
APT rejects expired signed metadata. Rollback validates signed index hashes
and each package's hash before it republishes the retained tree, then refreshes
and re-signs the metadata.

## Build a local repository

Use a dedicated repository signing key kept outside the repository and outside
the installed machine. The CLI accepts only its full primary fingerprint.
Never put a private key, passphrase, or exported secret key in this tree or in
the ISO. The generated `client/` subtree contains only the public key and an
optional deb822 source file.

```sh
gpg --list-secret-keys --with-colons
python3 packaging/apt/build_repo.py \
  --output /srv/localzet-apt \
  --suite resolute \
  --component main \
  --architecture amd64 \
  --signing-key FULL_PRIMARY_FINGERPRINT \
  --uri https://packages.example.invalid/localzet \
  dist/localzet-desktop_VERSION_all.deb
```

The URI is only written to the staged client source file; the tool does not
upload files. Publication requires Linux `renameat2` directory exchange when
replacing an existing repository. A per-output lock serializes publishers and
rollback operations; the lock file is a sibling of the output. The prior tree
is retained beside the published directory. If filesystem recovery itself
fails after an exchange, the tool reports and leaves its staging tree in place
for operator recovery instead of deleting it. Keep both trees on the same
filesystem. Review and test server permissions, HTTPS routing, backup,
rollback and key rotation before pointing a production client at the endpoint.

After reviewing the printed retained-tree path, restore it with the same full
primary fingerprint. The rollback verifies the old `InRelease` and detached
signature before exchanging directories, then retains the replaced tree:

```sh
python3 packaging/apt/build_repo.py \
  --output /srv/localzet-apt \
  --signing-key FULL_PRIMARY_FINGERPRINT \
  --rollback-from /srv/.localzet-apt.previous.TIMESTAMP.RANDOM
```

To inspect generated metadata and exercise APT locally, run:

```sh
python3 -m unittest -v tests.test_apt_repo
```

The test uses temporary package/key material and a local file source; it does
not publish to an external server or install packages into the host.

## Release integration still required

- Decide the canonical HTTPS endpoint, suite naming and supported
  architectures.
- Provision a dedicated signing key through the deployment secret manager;
  publish only its public key in a reviewed keyring package.
- Add CI build/release provenance and a separately authorized deployment job.
- Install the source and keyring only after repository ownership and update
  policy are reviewed; verify package pinning and Ubuntu package precedence.
- Test an actual installed disposable VM through initial install, signed
  update, invalid-signature rejection, rollback, and reboot.

Until these gates pass, Localzet updates are not available through system APT.
