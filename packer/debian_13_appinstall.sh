#!/bin/bash -eux
# Packer's execute_command invokes this as `bash <path>`, which makes the
# shebang's flags a no-op. Re-enable errexit/nounset/xtrace explicitly so
# provisioning failures abort the build instead of silently shipping a
# broken AMI.
set -eux

# aws-marketplace-utilities release with the shared pre/postinstall scripts
SCRIPT_VERSION=1.16.0
SCRIPT_PREINSTALL=debian_13_preinstall.sh
SCRIPT_POSTINSTALL=debian_13_postinstall.sh

# preinstall steps
curl -fO "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_PREINSTALL"
chmod +x "$SCRIPT_PREINSTALL"
./"$SCRIPT_PREINSTALL" --install-efs-utils
rm $SCRIPT_PREINSTALL

# start WordPress specific stuff
apt-get update
apt-get -y upgrade
apt-get install -y --no-install-recommends \
    acl \
    ca-certificates \
    curl \
    file \
    mariadb-client \
    rsync \
    xz-utils

# ses smtp integration
echo "msmtp msmtp/apparmor boolean false" | debconf-set-selections
apt-get install -y msmtp msmtp-mta

apt-get install -y --no-install-recommends apache2
a2dissite 000-default
rm -rvf /var/www/html
a2dismod mpm_event
a2enmod mpm_prefork

apt-get install -y libapache2-mod-php php-curl php-intl php-mysql php-xml php-zip php-mbstring
apt-get install -y php-imagick php-memcache php-uploadprogress

# conf.d path tracks the distro's PHP version (8.4 on Debian 13)
PHP_VER=$(php -r 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;')
PHP_CONF_D=/etc/php/$PHP_VER/apache2/conf.d
test -d "$PHP_CONF_D"

cat <<EOF > "$PHP_CONF_D"/opcache-recommended.ini
opcache.memory_consumption=128
opcache.interned_strings_buffer=8
opcache.max_accelerated_files=4000
opcache.revalidate_freq=2
opcache.fast_shutdown=1
EOF

cat <<EOF > "$PHP_CONF_D"/error-logging.ini
error_reporting = E_ERROR | E_WARNING | E_PARSE | E_CORE_ERROR | E_CORE_WARNING | E_COMPILE_ERROR | E_COMPILE_WARNING | E_RECOVERABLE_ERROR
display_errors = Off
display_startup_errors = Off
log_errors = On
error_log = /var/log/apache2/php-error.log
ignore_repeated_errors = On
ignore_repeated_source = Off
html_errors = Off
EOF

# configure apache
a2enmod rewrite
a2enmod ssl

WORDPRESS_VERSION=7.2

# download WordPress
curl https://wordpress.org/wordpress-$WORDPRESS_VERSION.zip -o /root/wordpress-$WORDPRESS_VERSION.zip
unzip /root/wordpress-$WORDPRESS_VERSION.zip -d /root
# remove unused plugins
rm /root/wordpress/wp-content/plugins/hello.php
rm -rf /root/wordpress/wp-content/plugins/akismet
# remove unused themes
rm -rf /root/wordpress/wp-content/themes/twentytwentythree
rm -rf /root/wordpress/wp-content/themes/twentytwentyfour
# upgrade folder
mkdir -p /root/wordpress/wp-content/upgrade
chown -R www-data:www-data /root/wordpress

# wp-cli (/root/install-wordpress.py runs `wp core install` with it at first boot)
curl -fsSL https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar -o /tmp/wp-cli.phar
chmod 755 /tmp/wp-cli.phar
mv /tmp/wp-cli.phar /usr/local/bin/wp
wp --allow-root --version

apt-get -y install python3-boto3
cat <<EOF > /root/check-secrets.py
#!/usr/bin/env python3

import boto3
import json
import subprocess
import sys
import uuid

region_name = sys.argv[1]
arn = sys.argv[2]

client = boto3.client("secretsmanager", region_name=region_name)
response = client.get_secret_value(
  SecretId=arn
)
current_secret = json.loads(response["SecretString"])
needs_update = False

# "username"/"password" are the WordPress administrator, used by
# /root/install-wordpress.py at first boot: keep them.
NEEDED_SECRETS_WITH_SIMILAR_REQUIREMENTS = [
    "AUTH_KEY",
    "SECURE_AUTH_KEY",
    "LOGGED_IN_KEY",
    "NONCE_KEY",
    "AUTH_SALT",
    "SECURE_AUTH_SALT",
    "LOGGED_IN_SALT",
    "NONCE_SALT"
]
for secret in NEEDED_SECRETS_WITH_SIMILAR_REQUIREMENTS:
  if not secret in current_secret:
    needs_update = True
    cmd = "random_value=\$(seed=\$(date +%s%N); tr -dc '[:alnum:]' < /dev/urandom | head -c 32; echo \$seed | sha256sum | awk '{print substr(\$1, 1, 32)}'); echo \$random_value"
    output = subprocess.run(cmd, stdout=subprocess.PIPE, shell=True).stdout.decode('utf-8').strip()
    current_secret[secret] = output
if needs_update:
  client.update_secret(
    SecretId=arn,
    SecretString=json.dumps(current_secret)
  )
else:
  print('Secrets already generated - no action needed.')
EOF
chown root:root /root/check-secrets.py
chmod 744 /root/check-secrets.py

# First-boot install (wp core install with the admin credentials from the
# stack's WordPress secret), run by the user data before Apache starts so the
# public installer (/wp-admin/install.php) is never offered. Uploaded by the
# file provisioner in packer/ami.json.
install -o root -g root -m 700 /tmp/install-wordpress.py /root/install-wordpress.py
rm /tmp/install-wordpress.py

cat <<EOF > /etc/apache2/sites-available/wordpress.conf
LogFormat "{\"time\":\"%{%Y-%m-%d}tT%{%T}t.%{msec_frac}tZ\", \"process\":\"%D\", \"filename\":\"%f\", \"remoteIP\":\"%a\", \"host\":\"%V\", \"request\":\"%U\", \"query\":\"%q\", \"method\":\"%m\", \"status\":\"%>s\", \"userAgent\":\"%{User-agent}i\", \"referer\":\"%{Referer}i\"}" cloudwatch
ErrorLogFormat "{\"time\":\"%{%usec_frac}t\", \"function\":\"[%-m:%l]\", \"process\":\"[pid%P]\", \"message\":\"%M\"}"

<VirtualHost *:80>
        ServerAdmin webmaster@localhost
        DocumentRoot /var/www/wordpress

        LogLevel warn
        ErrorLog /var/log/apache2/error.log
        CustomLog /var/log/apache2/access.log cloudwatch

        RewriteEngine On
        RewriteOptions Inherit

        <Directory /var/www/wordpress>
            Options -Indexes
            AllowOverride All
            Require all granted
            <IfModule mod_rewrite.c>
                RewriteEngine On
                RewriteBase /
                RewriteRule ^index.php$ - [L]
                RewriteCond %{REQUEST_FILENAME} !-f
                RewriteCond %{REQUEST_FILENAME} !-d
                RewriteRule . /index.php [L]
            </IfModule>
        </Directory>

        AddType application/x-httpd-php .php
        AddType application/x-httpd-php phtml pht php

        php_value memory_limit 128M
        php_value post_max_size 100M
        php_value upload_max_filesize 100M
</VirtualHost>
<VirtualHost *:443>
        ServerAdmin webmaster@localhost
        DocumentRoot /var/www/wordpress

        LogLevel warn
        ErrorLog /var/log/apache2/error-ssl.log
        CustomLog /var/log/apache2/access-ssl.log cloudwatch

        RewriteEngine On
        RewriteOptions Inherit

        <Directory /var/www/wordpress>
            Options -Indexes
            AllowOverride All
            Require all granted
            <IfModule mod_rewrite.c>
                RewriteEngine On
                RewriteBase /
                RewriteRule ^index.php$ - [L]
                RewriteCond %{REQUEST_FILENAME} !-f
                RewriteCond %{REQUEST_FILENAME} !-d
                RewriteRule . /index.php [L]
            </IfModule>
        </Directory>

        AddType application/x-httpd-php .php
        AddType application/x-httpd-php phtml pht php

        # self-signed cert
        # real cert is managed by the ELB
        SSLEngine on
        SSLCertificateFile /etc/ssl/certs/apache-selfsigned.crt
        SSLCertificateKeyFile /etc/ssl/private/apache-selfsigned.key

        php_value memory_limit 128M
        php_value post_max_size 100M
        php_value upload_max_filesize 100M
</VirtualHost>
EOF

# wordpress user
groupadd -g 2000 wordpress
useradd \
  --create-home \
  --home /home/wordpress \
  --comment "WordPress User" \
  --uid 2000 \
  --gid wordpress \
  --shell /bin/bash \
  wordpress

sed -i 's|^Subsystem\s\+sftp\s\+.*|Subsystem sftp internal-sftp|' /etc/ssh/sshd_config
sed -i '/^Subsystem.*internal-sftp/a \
Match User wordpress\n\tChrootDirectory /mnt/efs\n\tForceCommand internal-sftp -u 0002\n\tX11Forwarding no\n\tAllowTcpForwarding no\n' /etc/ssh/sshd_config

# Add wordpress to www-data group
usermod -aG www-data wordpress

mkdir /home/wordpress/.ssh
chmod 700 /home/wordpress/.ssh
chown wordpress:wordpress /home/wordpress/.ssh

# ALB health check endpoint (/elb-check, the target group's HealthCheckPath).
# "/" can't be used: on a site whose installer hasn't been run WordPress answers
# it with a 302 to /wp-admin/install.php, and it only tells whether WordPress
# renders a page, not why it can't.
# The stack's user data waits for it before signalling CloudFormation.
# This script lives outside the WordPress docroot and doesn't load WordPress:
# it answers 200 only when Apache runs PHP, the WordPress files on EFS are
# readable and the database in wp-config.php answers a query, else 503.
mkdir -p /var/www/elb-check/stub
cat <<'EOF' > /var/www/elb-check/elb-check.php
<?php
// ALB target group health check, served at /elb-check (see the pattern's
// packer/debian_13_appinstall.sh). The response is only "ok" or "unavailable".
header('Content-Type: text/plain');
header('Cache-Control: no-store');

function oe_unavailable() {
    while (ob_get_level() > 0) {
        ob_end_clean();
    }
    http_response_code(503);
    echo "unavailable\n";
    exit;
}

$wp_dir = '/var/www/wordpress';
if (!is_readable($wp_dir . '/wp-config.php') || !is_readable($wp_dir . '/wp-includes/version.php')) {
    oe_unavailable();
}

// wp-config.php ends with require_once ABSPATH . 'wp-settings.php'. Point
// ABSPATH at an empty stub so only its settings (DB_*) are read and WordPress
// (plugins, themes, the installer and its redirects) never runs.
define('ABSPATH', __DIR__ . '/stub/');
ob_start();
try {
    require $wp_dir . '/wp-config.php';
} catch (Throwable $e) {
    oe_unavailable();
}
ob_end_clean();
if (!defined('DB_HOST') || !defined('DB_USER') || !defined('DB_PASSWORD') || !defined('DB_NAME')) {
    oe_unavailable();
}

$host = DB_HOST;
$port = 3306;
if (preg_match('/^(.+):(\d+)$/', $host, $m)) {
    $host = $m[1];
    $port = (int) $m[2];
}
mysqli_report(MYSQLI_REPORT_OFF);
$db = mysqli_init();
$db->options(MYSQLI_OPT_CONNECT_TIMEOUT, 3);
$db->options(MYSQLI_OPT_READ_TIMEOUT, 3);
$flags = defined('MYSQL_CLIENT_FLAGS') ? MYSQL_CLIENT_FLAGS : 0;
if (!@$db->real_connect($host, DB_USER, DB_PASSWORD, DB_NAME, $port, null, $flags)) {
    oe_unavailable();
}
$result = $db->query('SELECT 1');
$db->close();
if ($result === false) {
    oe_unavailable();
}
echo "ok\n";
EOF
: > /var/www/elb-check/stub/wp-settings.php
chown -R root:root /var/www/elb-check
chmod 755 /var/www/elb-check /var/www/elb-check/stub
chmod 644 /var/www/elb-check/elb-check.php /var/www/elb-check/stub/wp-settings.php
# Without mod_php Apache would send the .php file as a static 200, so the
# location is denied (403, unhealthy) unless PHP is loaded.
cat <<'EOF' > /etc/apache2/conf-available/elb-check.conf
Alias /elb-check /var/www/elb-check/elb-check.php
<Directory /var/www/elb-check>
    Options None
    AllowOverride None
    <IfModule php_module>
        Require all granted
    </IfModule>
    <IfModule !php_module>
        Require all denied
    </IfModule>
</Directory>
EOF
a2enconf elb-check

# db connect helper (run with sudo: the credentials under /opt/oe/patterns are root-only)
cat <<'EOF' > /usr/local/bin/connect-to-db
#!/usr/bin/env bash

host=`jq -r '.host' /opt/oe/patterns/wordpress/db.json`
port=`jq -r '.port' /opt/oe/patterns/wordpress/db.json`
username=`jq -r '.username' /opt/oe/patterns/wordpress/db-secret.json`
password=`jq -r '.password' /opt/oe/patterns/wordpress/db-secret.json`

# Pass the credentials in a private option file, not on the command line,
# where every local user could read the password in ps.
cnf=$(mktemp)
trap 'rm -f "$cnf"' EXIT
printf '[client]\nuser=%s\npassword="%s"\nhost=%s\nport=%s\n' "$username" "$password" "$host" "$port" > "$cnf"
mysql --defaults-extra-file="$cnf" wordpress
EOF
chmod 755 /usr/local/bin/connect-to-db

a2ensite wordpress

# apache2 will be enabled / started on boot
systemctl disable apache2

# post install steps
curl -fO "https://raw.githubusercontent.com/ordinaryexperts/aws-marketplace-utilities/$SCRIPT_VERSION/packer_provisioning_scripts/$SCRIPT_POSTINSTALL"
chmod +x "$SCRIPT_POSTINSTALL"
./"$SCRIPT_POSTINSTALL"
rm $SCRIPT_POSTINSTALL
