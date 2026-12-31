import importlib.util
import json
import os
import re
import subprocess

import pytest

from tests.unit.test_wordpress_stack import PACKER_SCRIPT, _user_data_sub, synth

PACKER_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "..", "packer")
INSTALL_SCRIPT = os.path.join(PACKER_DIR, "install-wordpress.py")
PASSWORD = "Gen3ratedAdminPassw0rdFromSecret1"


def load_installer():
    spec = importlib.util.spec_from_file_location("install_wordpress", INSTALL_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeStore:
    def __init__(self, secret):
        self.secret = dict(secret)
        self.stored = None

    def read(self):
        return dict(self.secret)

    def store_admin(self, username, password):
        self.stored = (username, password)
        self.secret.update(username=username, password=password)


class FakeWp:
    """Stands in for WP-CLI: records calls, keeps an installed flag."""

    def __init__(self, installed=False, install_rc=0, install_stdout=None, install_stderr=""):
        self.installed = installed
        self.install_rc = install_rc
        self.install_stdout = install_stdout
        self.install_stderr = install_stderr
        self.calls = []

    def __call__(self, *args, stdin=None):
        self.calls.append((args, stdin))
        if args[:2] == ("core", "is-installed"):
            return subprocess.CompletedProcess(args, 0 if self.installed else 1, "", "")
        if args[:2] == ("core", "install"):
            if self.install_rc == 0 and self.install_stdout is None:
                # WP-CLI echoes the command it built from --prompt, password included
                stdout = f"wp core install --admin_password='{stdin.strip()}'\nSuccess: WordPress installed successfully.\n"
                self.installed = True
            else:
                stdout = self.install_stdout or ""
            return subprocess.CompletedProcess(args, self.install_rc, stdout, self.install_stderr)
        raise AssertionError(args)

    def install_calls(self):
        return [c for c in self.calls if c[0][:2] == ("core", "install")]


@pytest.fixture
def installer(monkeypatch):
    module = load_installer()
    monkeypatch.setattr(module, "RETRY_DELAY", 0)
    return module


def test_installs_with_the_secret_credentials_on_stdin(installer, monkeypatch, capsys):
    fake = FakeWp()
    monkeypatch.setattr(installer, "wp", fake)
    store = FakeStore({"username": "admin", "password": PASSWORD, "AUTH_KEY": "k"})
    assert installer.run("us-east-1", "arn", "https://wp.example.com", "admin@example.com", store=store) == 0
    [(args, stdin)] = fake.install_calls()
    assert stdin == PASSWORD + "\n"
    assert "--prompt=admin_password" in args
    assert "--url=https://wp.example.com" in args
    assert "--admin_user=admin" in args
    assert "--admin_email=admin@example.com" in args
    assert "--skip-email" in args
    # never on the command line, never in output
    assert not any(PASSWORD in a for a in args)
    assert PASSWORD not in capsys.readouterr().out
    assert store.stored is None


def test_wp_cli_command_line_never_holds_the_password(installer):
    assert not any("pass" in a for a in installer.WP)
    assert installer.WP[:4] == ["runuser", "-u", "www-data", "--"]


def test_installed_site_is_left_alone(installer, monkeypatch):
    fake = FakeWp(installed=True)
    monkeypatch.setattr(installer, "wp", fake)

    class NoStore:
        def read(self):
            raise AssertionError("the secret must not be read for an installed site")

    assert installer.run("us-east-1", "arn", "https://x", "a@x", store=NoStore()) == 0
    assert fake.install_calls() == []


def test_already_installed_answer_changes_nothing(installer, monkeypatch):
    fake = FakeWp(install_stdout="WordPress is already installed.\n")
    monkeypatch.setattr(installer, "wp", fake)
    store = FakeStore({"AUTH_KEY": "k"})  # no password: one would be generated
    assert installer.run("us-east-1", "arn", "https://x", "a@x", store=store) == 0
    # a generated password is only stored when this run installed the site
    assert store.stored is None


def test_missing_password_is_generated_and_stored_after_install(installer, monkeypatch, capsys):
    fake = FakeWp()
    monkeypatch.setattr(installer, "wp", fake)
    store = FakeStore({"AUTH_KEY": "k"})
    assert installer.run("us-east-1", "arn", "https://x", "a@x", store=store) == 0
    username, password = store.stored
    assert username == "admin"
    assert len(password) == installer.PASSWORD_LENGTH
    assert re.fullmatch(r"[A-Za-z0-9]+", password)
    [(_, stdin)] = fake.install_calls()
    assert stdin == password + "\n"
    assert password not in capsys.readouterr().out


def test_failures_are_retried_redacted_and_reported(installer, monkeypatch, capsys):
    fake = FakeWp(install_rc=1, install_stderr=f"Error: could not use {PASSWORD}\n")
    monkeypatch.setattr(installer, "wp", fake)
    monkeypatch.setattr(installer, "ATTEMPTS", 3)
    store = FakeStore({"username": "admin", "password": PASSWORD})
    assert installer.run("us-east-1", "arn", "https://x", "a@x", store=store, sleep=lambda s: None) == 1
    assert len(fake.install_calls()) == 3
    out = capsys.readouterr().out
    assert PASSWORD not in out
    assert "********" in out


def test_secret_store_keeps_the_salts_when_storing_the_admin(installer):
    class Client:
        def __init__(self):
            self.secret = {"AUTH_KEY": "k", "NONCE_SALT": "s"}

        def get_secret_value(self, SecretId):
            return {"SecretString": json.dumps(self.secret)}

        def update_secret(self, SecretId, SecretString):
            self.secret = json.loads(SecretString)

    client = Client()
    installer.SecretStore("us-east-1", "arn", client=client).store_admin("admin", PASSWORD)
    assert client.secret == {"AUTH_KEY": "k", "NONCE_SALT": "s", "username": "admin", "password": PASSWORD}


def test_ami_bakes_the_installer_and_keeps_the_admin_credentials():
    with open(PACKER_SCRIPT) as f:
        script = f.read()
    with open(os.path.join(PACKER_DIR, "ami.json")) as f:
        ami = json.load(f)
    uploads = [p for p in ami["provisioners"] if p["type"] == "file"]
    assert {"type": "file", "source": "./packer/install-wordpress.py", "destination": "/tmp/install-wordpress.py"} in uploads
    # uploaded before the shell provisioner that installs it
    assert ami["provisioners"].index(uploads[0]) < next(
        i for i, p in enumerate(ami["provisioners"]) if p.get("script") == "./packer/debian_13_appinstall.sh"
    )
    assert "install -o root -g root -m 700 /tmp/install-wordpress.py /root/install-wordpress.py" in script
    assert "mv /tmp/wp-cli.phar /usr/local/bin/wp" in script
    # check-secrets.py used to delete the generated admin username/password
    assert "del current_secret['password']" not in script
    assert "del current_secret['username']" not in script


def test_user_data_installs_before_apache_and_gates_the_signal():
    script, _ = _user_data_sub(synth())
    call = '/root/install-wordpress.py ${AWS::Region} "$SECRET_ARN" "https://$DNS_HOSTNAME" "admin@${HostedZoneName}"'
    assert call in script
    # after wp-config.php and its www-data ownership exist, before Apache serves anything
    assert script.index("chmod 640 /mnt/efs/wordpress/wp-config.php") < script.index(call)
    assert script.index(call) < script.index("systemctl start apache2")
    assert re.search(re.escape(call) + r" \\\n\s+&& systemctl enable apache2", script)
