# AppArmor profile for `bwrap` on Ubuntu 24.04+

Ubuntu 24.04 restricts unprivileged user namespaces via AppArmor (`kernel.apparmor_restrict_unprivileged_userns=1`). Rather than disabling that restriction for every program on the host via `sysctl`, install [`malyutka-bwrap`](malyutka-bwrap) so **only** `/usr/bin/bwrap` is permitted to create user namespaces:

```sh
sudo install -m 0644 docs/apparmor/malyutka-bwrap /etc/apparmor.d/malyutka-bwrap
sudo apparmor_parser -r /etc/apparmor.d/malyutka-bwrap
./malyutka doctor
```

Expected output:

```
sandbox: bwrap OK (/usr/bin/bwrap)
```

To remove the profile later:

```sh
sudo apparmor_parser -R /etc/apparmor.d/malyutka-bwrap
sudo rm -f /etc/apparmor.d/malyutka-bwrap
```

> Note: Ubuntu 24.04 ships a stock `/etc/apparmor.d/bwrap` profile in newer `apparmor` package updates. If `/etc/apparmor.d/bwrap` already exists on your system, check `aa-status | grep bwrap` first to avoid defining two conflicting profiles attached to `/usr/bin/bwrap`.
