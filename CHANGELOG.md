# Unreleased

* The Marketplace usage instructions no longer tell you to run the WordPress install wizard, which 3.3.0 removed. They now say to log in at `/wp-admin` with the username and password from the stack's WordPress secret.

# 3.3.0

* **Security:** a new stack no longer serves the public WordPress installer (`/wp-admin/install.php`). Before, whoever opened the site first could create the administrator account and take over the site; the admin password the stack generated was never used. The instance now installs WordPress at first boot, before Apache starts, with WP-CLI (`wp core install`):
  * Administrator: the `username` (`admin`) and `password` keys of the stack's WordPress secret (`<stack name>/wordpress/secret`, or the `WordPressArn` secret). Log in at `/wp-admin` with them; see "First Login" in the README.
  * Site URL `https://<DnsHostname>`, site title "WordPress", admin email `admin@<DnsRoute53HostedZoneName>` (the stack has no email parameter). Change the title and email in Settings > General and Users > Profile. No install email is sent.
  * The install script is baked into the AMI (`/root/install-wordpress.py`). It passes the password to WP-CLI on stdin and never logs it.
  * It does nothing on a site that is already installed: replacing instances, updating the stack or bumping `AsgReprovisionString` never reinstalls WordPress or changes a password. Instances that start together take a lock on EFS, so only one installs.
  * If WordPress can't be installed (for example the database isn't reachable within 5 minutes), Apache isn't started and the instance signals failure, instead of serving the installer.
* `check-secrets.py` no longer removes the generated `username`/`password` from the WordPress secret. Stacks created before this release had them removed; their sites are already installed, so nothing changes for them. If such a stack's WordPress was never installed, the update installs it with a newly generated password, which it stores in the secret.
* The `FirstUseInstructions` output now explains how to log in instead of pointing to the install wizard.
* Rebuilt AMI with the install script. WP-CLI's download now fails the AMI build on an HTTP error instead of installing an error page as `wp`.
* Fix the self-signed certificate Apache uses between the load balancer and the instance: its CN was the literal text `$DNS_HOSTNAME_TRUNCATED` instead of the site's hostname (first 64 characters).
* Upgrade oe-patterns-cdk-common 4.11.0 -> 4.12.0. Deleting the stack now schedules the `<stack name>/instance/credentials` secret (SES SMTP credentials) for deletion with a 7-day recovery window; before, it was left behind. To keep it, restore it within 7 days with `aws secretsmanager restore-secret --secret-id <stack name>/instance/credentials`. Stack updates never delete it. No other resource changes.
* aws-marketplace-utilities provisioning scripts 1.15.0 -> 1.16.0: the AMI no longer contains qemu (`qemu-utils` and the `cloud-image-utils` / `cloud-utils` / `cloud-initramfs-growroot` packages that pulled it in). Root volume growth still works through cloud-init.
* devenv image 2.8.7 -> 2.8.9 (build and publish tooling only; no change to the deployed stack)
* README: a section on deploying the stack with an AI agent.
* Bump versioned AMI parameter to `AsgAmiIdv330`

Upgrading from 3.2.x: the stack update replaces the instances (rolling update). Posts, uploads, users and settings are kept: they live in the database and on EFS. On a site that is already installed nothing else changes: the installer is not run again and no password changes. If your stack's WordPress was never installed (the install wizard was never completed), the update installs it: the instance generates a new admin password, stores it as the `password` key of the `<stack name>/wordpress/secret` secret (username `admin`), and the public install wizard is no longer offered. Log in at `https://<DnsHostname>/wp-admin` with those credentials (Secrets Manager console > the secret > "Retrieve secret value"); see "First Login" in the README.

# 3.2.2

* The ALB health check now uses `/elb-check` instead of `/`. On a new stack, `/` answers 302 (to the WordPress installer) until the installer is run, so the target was reported unhealthy (`Target.ResponseCodeMismatch`). `/elb-check` is a small PHP script in the AMI, outside the WordPress docroot (`/var/www/elb-check`), that doesn't load WordPress. It answers 200 when Apache runs PHP, the WordPress files on EFS are readable and the database answers a query, and 503 (or 403 if PHP isn't loaded) otherwise. Its response is only `ok` or `unavailable`. The Host header doesn't matter and no login is needed. The ASG still uses EC2 health checks, so a database outage marks targets unhealthy but doesn't replace instances.
* Instances signal CloudFormation only after `/elb-check` answers 200 on the instance (up to 5 minutes), not as soon as Apache starts. An instance that can't serve the site now fails its launch or rolling update instead of reporting success.
* Rebuilt AMI with the `/elb-check` script and its Apache conf. The `connect-to-db` helper is now also part of the AMI instead of being written by the user data, and the user data no longer fetches the instance credentials twice. Together these keep the user data under EC2's 16 KiB limit, which it was within 65 bytes of.
* The user data now references each stack value that contains the stack name (the log group and secret names) once, and writes the CloudWatch agent's log list one entry per line. It now stays under EC2's 16 KiB limit for stack names up to CloudFormation's 128-character maximum. Before, a long stack name could push it over the limit, and the launch template failed with `InvalidUserData.Malformed`.
* aws-marketplace-utilities provisioning scripts 1.14.0 -> 1.15.0 (no change to the Debian provisioning steps).
* Bump versioned AMI parameter to `AsgAmiIdv322`

Upgrading from 3.2.1: the stack update replaces the instances. While the new instance starts, about half of the requests can get a 502 for about 2 minutes (measured on a one-instance stack), because the ALB sends traffic to both instances while neither passes the new health check. Run the update in a quiet period. Posts, uploads and settings are kept: they live in the database and on EFS.

# 3.2.1

* Secret files on the instance are no longer world-readable (applied when instances are replaced, e.g. by bumping `AsgReprovisionString`):
  * `/opt/oe/patterns` (instance, app-salt and DB credential JSON) is now root-only: directories `0700`, files `0600`. Run `connect-to-db` with `sudo`.
  * `/etc/msmtprc` (SES SMTP credentials) is now `root:www-data 0640`, so PHP mail still works.
  * `wp-config.php` (DB password, auth keys and salts) is now `www-data:www-data 0640` and is reset to that on every instance launch. Other site files keep `664`/`2775`.
* `connect-to-db` passes the database credentials in a temporary root-only option file instead of on the `mysql` command line, where other local users could see the password with `ps`.
* Files under `/opt/oe/patterns` are now overwritten instead of appended to, so re-running the user data no longer produces invalid JSON.
* Rebuilt AMI with current Debian 13 package updates (aws-marketplace-utilities provisioning scripts 1.11.0 -> 1.14.0; no change to the Debian provisioning steps). WordPress 7.2 is unchanged.
* Upgrade oe-patterns-cdk-common 4.7.0 -> 4.11.0. The ASG system log group (boot and OS logs: cloud-init, syslog, auth.log) now keeps logs for 90 days instead of 2 years; on stack update, CloudWatch expires events older than 90 days. The app log group still keeps 2 years. No other resource changes.
* Bump versioned AMI parameter to `AsgAmiIdv321`

# 3.2.0

* Move the AMI from Ubuntu 22.04 / PHP 8.1 (out of upstream security support) to Debian 13 (trixie) / PHP 8.4. Debian ships security fixes for the whole package set for free (Ubuntu LTS gates many of them, such as ImageMagick, behind Ubuntu Pro).
  * Plugins and themes that don't support PHP 8.4 may break; check them before updating the stack.
  * The SSH user for the EC2 key pair is now `admin` (was `ubuntu`). SFTP access for the `wordpress` user is unchanged.
* SFTP uploads no longer remove group write. Files and folders uploaded without explicit permissions (the WinSCP and FileZilla defaults) are now group-writable, so WordPress can update or remove plugins and themes uploaded that way. The OpenSSH `sftp` command sends your local permissions, so run `chmod -R g+w <dir>` locally before `put -r`.
* WordPress 7.0.2 -> 7.2 for new deployments. On an existing stack the WordPress files live on EFS and WordPress updates core itself (Dashboard > Updates), so the new AMI changes only the OS and PHP.
* Upgrade oe-patterns-cdk-common 4.5.2 -> 4.7.0: Aurora MySQL `8.0.mysql_aurora.3.04.2` -> `8.0.mysql_aurora.3.10.6` (LTS). Aurora MySQL 3.04 is past end of standard support. The stack update upgrades the cluster in place; the database is offline for a few minutes, so run it in a maintenance window.
* devenv 2.8.4 -> 2.8.7
* Bump versioned AMI parameter to `AsgAmiIdv320`
* Flatten Marketplace pricing to $0.02/hr across all instance dimensions

# 3.1.0

Upgrade WordPress to the latest stable release.

* WordPress 7.0.2 (was 6.9.4)
* AMI parameter renamed `AsgAmiIdv300` -> `AsgAmiIdv310` (routine per-release rename; not a breaking change on its own, but as with any AMI swap, existing stacks pick up the new AMI only on next `AsgReprovisionString` bump / instance replacement)

No CDK library changes (`aws-cdk-lib` 2.225.0, `oe-patterns-cdk-common` 4.5.1 unchanged) and no CloudFormation parameter/resource changes beyond the AMI parameter rename.

# 3.0.0

Major modernization release bringing the pattern current with the latest WordPress, devenv tooling, and the Marketplace Catalog API workflow.

**Stack components**

* WordPress 6.9.4 (was 6.7.2)
* Apache 2.4 / PHP 8.1 / Ubuntu 22.04 (unchanged)
* `aws-cdk-lib` 2.225.0 (was 2.120.0)
* `oe-patterns-cdk-common` 4.5.1 (was 4.2.4); EFS elastic throughput defaults from 4.2.4 are retained
* devenv image 2.8.4 (was 2.5.5); requires `--break-system-packages` for pip on Ubuntu 24.04 base
* `aws-marketplace-utilities` packer scripts 1.10.3 (was 1.6.0); fixes silent `--install-efs-utils` failures (rustup PATH under `sudo -E`, missing `cmake` and `golang-go` for `aws-lc-fips-sys` build, explicit `.deb` existence check)

**Breaking changes for existing 2.x deployments**

* AMI parameter renamed `AsgAmiId` -> `AsgAmiIdv300`. Existing 2.x stacks cannot be updated in place - a 3.0.0 stack must be deployed fresh.
* Aurora MySQL engine version may be bumped by the upgraded `oe-patterns-cdk-common`; existing stacks should expect a maintenance-window apply.

**New behavior**

* Versioned AMI parameter convention introduced (`NEXT_RELEASE_PREFIX = "v300"`, `ami_id_param_name_suffix` on `Asg`) so each release has a distinct parameter name and CloudFormation can't silently reuse the prior AMI.
* AWS Marketplace submission flow ready for the Catalog API (`make marketplace-validate` / `marketplace-submit` / `marketplace-status`); pattern publishing is no longer driven by the deprecated `plf_config.yaml` spreadsheet flow.
* `test/integration/` playwright scaffold added; `make test-integration` runs an end-to-end smoke test (install wizard -> admin login -> Gutenberg post -> public render) against the deployed dev stack.
* Packer appinstall script now sets `set -eux` explicitly so provisioning failures abort the build instead of silently shipping a broken AMI (packer's `execute_command` invokes the script as `bash <path>`, which treats the shebang as a comment).
* `docker-compose.yml` now mounts `~/.aws` and forwards `AWS_PROFILE`, matching the Mastodon/Drupal patterns; previously this repo required exporting individual `AWS_*` vars.

**Removed / cleanup**

* Dropped dead `DEFAULT_WORDPRESS_SOURCE_URL` constant from `wordpress_stack.py`. The pre-2.0.0 CodePipeline + CodeDeploy + Lambda seed-bucket flow was removed in 2.0.0; the constant lingered but was never read. Pattern install path is now the AMI-baked WordPress copied to EFS at first boot.
* Stripped stale `PipelineArtifactBucketName` / `SourceArtifactBucketName` / `SourceArtifactObjectKey` parameters from `test/.taskcat.yml` and `test/main-test/.taskcat.yml` - leftover from the same pre-2.0.0 pipeline flow.
* Folded the previously unreleased work (WordPress 6.8.1, EFS permission fixes, root volume size increase, oe-patterns-cdk-common 4.2.4) into this release.

# 2.1.0

* Use v4 of upload-artifact github action
* Upgrade to WordPress 6.7.2
* Require DNS Parameters
* Fix loopback errors when restricting ALB CIDR
* Fix tests again
* Upgrade to Docker Compose V2
* Support SFTP via NLB
* Upgrade oe-patterns-cdk-common to 4.2.0
* Add AsgAmiId param for self-service marketplace support

# 2.0.0

* fix region tests
* fix tests
* Upgrade oe-patterns-cdk-common to 3.20.2
* Upgrade MySQL Aurora database to 8.0 *causes downtime during deployment*
* Upgrade OE devenv to 2.5.3 *updates pricing*
* Use stock WordPress instead of Bedrock - moved Bedrock to new pattern
* Use WordPress 6.6.1

# 1.4.1

* linting cleanup
* Add additional documentation regarding IAM resources
* ignore plf*.xlsx

# 1.4.0

* New rsync approach for CodeDeploy to minimize downtime
* Upgrade CDK to 2.44.0
* Upgrade MySQL Aurora to 5.7.mysql_aurora.2.11.1
* Switch to OE common CDK constructs
* Switch to Ubuntu 22.04
* SES SMTP email integration
* Upgrade to PHP 8.1
* Upgrade default WP Bedrock install to 6.2.2
* Smaller default instance sizes
* Add PHP intl extension

# 1.3.0

* Lifecycle management support for EFS
* AWS Backup support for EFS
* Parameterize RDS backup retention period
* Use common make targets
* Upgrade CDK to 1.137.0
* Upgrade oe-patterns-cdk-common to 2.0.2
* Upgrade devenv nodejs to 14.x
* Upgrade taskcat to 0.9.29
* Upgrade default WP Bedrock install to 5.8

# 1.2.0

* Updating packages to resolve CVE-2021-3177
* Fix expired cert for dev account

# 1.1.0

* Add AppAsgKeyName for optional SSH access
* Update descriptions and tags
* Add option to restrict IP CIDR on ALB SG

# 1.0.0

* Initial development
* Remove CloudFront
* Remove ElastiCache
* Upgrade CDK to 1.83.0
* Require ACM Certificate
* Taskcat testing setup
