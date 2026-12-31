#!/usr/bin/env python3
"""Install WordPress at first boot, so the public installer is never offered.

Baked into the AMI as /root/install-wordpress.py (packer/ami.json uploads it,
packer/debian_13_appinstall.sh installs it); the stack's user data runs it
before Apache starts:

    install-wordpress.py REGION SECRET_ARN SITE_URL ADMIN_EMAIL

Until WordPress is installed, /wp-admin/install.php lets whoever reaches the
site first create the administrator account. This runs `wp core install` with
the administrator username and password from the stack's WordPress secret
(the "username" and "password" keys; Secrets Manager generates them with the
stack).

It never touches a site that is already installed: on instance replacement,
stack updates or a restored database `wp core is-installed` succeeds and it
exits without reading the secret. `wp core install` itself also refuses to
run on an installed site. Instances started together take a lock on EFS, so
only one of them installs.

A secret without a password (stacks created before this script existed had
theirs removed by check-secrets.py, or a secret passed in as WordPressArn)
gets a generated one, stored in the secret once the install succeeds.

The password is never printed or logged (this script's output goes to
cloud-init-output.log, which is shipped to CloudWatch) and never appears on a
command line: WP-CLI reads it on stdin (--prompt=admin_password). WP-CLI
echoes the command it built from the prompt, password included, to stdout,
so its stdout is only checked, never printed.
"""

import fcntl
import json
import os
import secrets
import string
import subprocess
import sys
import time

WP_PATH = "/var/www/wordpress"
WP = [
    "runuser", "-u", "www-data", "--",
    "env", "HOME=/tmp", "WP_CLI_DISABLE_AUTO_CHECK_UPDATE=1",
    "/usr/local/bin/wp", f"--path={WP_PATH}",
]
LOCK_FILE = "/mnt/efs/.wordpress-install.lock"
SITE_TITLE = "WordPress"
DEFAULT_ADMIN_USERNAME = "admin"
PASSWORD_LENGTH = 32
INSTALLED = "Success: WordPress installed successfully."
# The database answers within seconds on a new stack; allow for a slow start.
ATTEMPTS = 30
RETRY_DELAY = 10


def log(message):
    print(f"install-wordpress: {message}", flush=True)


def wp(*args, stdin=None):
    return subprocess.run(WP + list(args), input=stdin, capture_output=True, text=True)


def is_installed():
    # 0 when installed; 1 when not installed or the database can't be reached
    return wp("core", "is-installed").returncode == 0


def redact(text, password):
    return text.replace(password, "********") if password else text


def generate_password():
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(PASSWORD_LENGTH))


class SecretStore:
    def __init__(self, region, arn, client=None):
        if client is None:
            import boto3
            client = boto3.client("secretsmanager", region_name=region)
        self.client = client
        self.arn = arn

    def read(self):
        return json.loads(self.client.get_secret_value(SecretId=self.arn)["SecretString"])

    def store_admin(self, username, password):
        # re-read so the salts check-secrets.py wrote are kept
        current = self.read()
        current["username"] = username
        current["password"] = password
        self.client.update_secret(SecretId=self.arn, SecretString=json.dumps(current))


def install(store, site_url, admin_email):
    """Install WordPress unless it is installed. Returns True when it installed."""
    secret = store.read()
    username = secret.get("username") or DEFAULT_ADMIN_USERNAME
    password = secret.get("password") or ""
    generated = not password
    if generated:
        password = generate_password()
        log("the WordPress secret has no admin password; generating one")
    result = wp(
        "core", "install",
        f"--url={site_url}",
        f"--title={SITE_TITLE}",
        f"--admin_user={username}",
        f"--admin_email={admin_email}",
        "--skip-email",
        "--prompt=admin_password",
        stdin=password + "\n",
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"wp core install exited {result.returncode}: {redact(result.stderr, password).strip()}"
        )
    if INSTALLED not in result.stdout:
        # "WordPress is already installed.": another instance won the race
        # without holding the lock, or the database was unreachable for the
        # is-installed check. Nothing was changed.
        log("WordPress was already installed; nothing changed")
        return False
    if generated:
        store.store_admin(username, password)
        log("stored the generated admin password in the WordPress secret")
    log(f"installed WordPress for {site_url}; administrator: {username}")
    return True


def run(region, secret_arn, site_url, admin_email, store=None, sleep=time.sleep):
    for attempt in range(1, ATTEMPTS + 1):
        if is_installed():
            log("WordPress is already installed; nothing to do")
            return 0
        try:
            install(store or SecretStore(region, secret_arn), site_url, admin_email)
            return 0
        except Exception as e:
            log(f"attempt {attempt}/{ATTEMPTS} failed: {e}")
            if attempt < ATTEMPTS:
                sleep(RETRY_DELAY)
    log("giving up: WordPress is not installed")
    return 1


def main(argv):
    if len(argv) != 5:
        print(f"usage: {argv[0]} REGION SECRET_ARN SITE_URL ADMIN_EMAIL", file=sys.stderr)
        return 2
    _, region, secret_arn, site_url, admin_email = argv
    if is_installed():
        log("WordPress is already installed; nothing to do")
        return 0
    # Instances launched together share EFS: one installs, the others then
    # find it installed.
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX)
        return run(region, secret_arn, site_url, admin_email)
    finally:
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
