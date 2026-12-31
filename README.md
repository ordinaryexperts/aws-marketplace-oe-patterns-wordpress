![Ordinary Experts Logo](https://ordinaryexperts.com/img/logo.png)

# WordPress on AWS by FOSSonCloud

A FOSSonCloud AWS Marketplace Product.

WordPress on AWS by FOSSonCloud is an open-source AWS CloudFormation template + custom AMI that offers an easy-to-install AWS infrastructure solution for quickly deploying a production-ready WordPress site.

* [WordPress](https://wordpress.org/) is open source software you can use to create a beautiful website, blog, or app.

## Deploy with an AI agent

AI coding agents (Claude Code, Codex, Kiro, Cursor and others) can deploy this stack for you. Point your agent at the [deploy guide](https://fossoncloud.com/deploy/wordpress/) ([Markdown](https://fossoncloud.com/deploy/wordpress/index.md)), or install the [FOSSonCloud agent skill](https://github.com/ordinaryexperts/fossoncloud-agent-skills) and ask: "Install WordPress on AWS". The only step you do yourself is subscribing on AWS Marketplace.

## Product Setup

For this pattern to work, you must first:

1. Have an AWS Route 53 Hosted Zone configured in your account
1. Have an AWS Certificate Manager certificate provisioned for the desired hostname

After that you can just launch the CloudFormation stack and fill out the required parameters.

## First Login

The stack installs WordPress for you, so the WordPress install wizard is never shown and nobody else can claim a new site before you log in.

1. Open the `DnsSiteUrlOutput` link from the stack outputs and add `/wp-admin` (for example `https://www.example.com/wp-admin`).
1. Log in with the username and password stored in the stack's WordPress secret in AWS Secrets Manager: the `username` (`admin`) and `password` keys of the secret named `<stack name>/wordpress/secret`, or of the secret you passed in the `WordPressArn` parameter. In the Secrets Manager console, open the secret and choose "Retrieve secret value".
1. Change these right away:
   * Users > Profile: your email address and, if you like, a new password. The admin email starts as `admin@<DnsRoute53HostedZoneName>`.
   * Settings > General: the Site Title (starts as "WordPress") and the Administration Email Address (also `admin@<DnsRoute53HostedZoneName>`).

Changing the password in WordPress does not update the secret, and the stack never resets it: replacing instances, updating the stack or changing `AsgReprovisionString` leaves an installed site, its users and passwords as they are. The secret only holds the password the site was installed with.

If you created the secret yourself and passed it as `WordPressArn` without a `password` key, the instance generates one, installs WordPress with it and stores it in the secret.

## Technical Details

* Debian 13 (trixie)
* Apache 2.4
* PHP 8.4

The AWS stack uses Amazon Elastic Compute Cloud (Amazon EC2), Amazon Virtual Public Cloud (Amazon VPC), Amazon Aurora, Amazon Elastic File System (Amazon EFS), Amazon Simple Email Service (Amazon SES), AWS Systems Manager, and Amazon Secrets Manager.

Automatically configured to support auto-scaling through AWS Autoscaling Groups, this solution leverages an EFS file system to share user generated content between application servers.

Direct access to the EC2 instance for maintenance and customizations is possible through AWS Systems Manager Agent which is running as a service on the instance. For access, locate the EC2 instance in the AWS console dashboard, select it and click the "Connect" button, selecting the "Session Manager" option.

### wp-config.php Customization

In order to add custom values to the wp-config.php file, create an SSM Parameter of type Secure String. Enter the value of the PHP code to be inserted into wp-config.php into the value of the SSM Parameter. Then include the ARN of the SSM Parameter as the `CustomWpConfigParameterArn` CloudFormation parameter.

In order for changes in the SSM Parameter value to be deployed to the WordPress site, update the `AsgReprovisionString` value to any different value (for example, today's date), and update the CloudFormation stack. This will cause the EC2 instance to be reprovisioned, which will fetch the latest configuration from the specified SSM Parameter.

### SFTP Access

There are two ways you can transfer files to the instance, either using AWS Systems Manager or native SFTP.

#### AWS Systems Manager

In order to transfer files between a local workstation and the EC2 instance, similar to an SFTP experience, the AWS Systems Manager can be used to forward the SFTP traffic from the EC2 instance to a local computer.

For this to work, the stack must be configured to use the `AsgKeyName` parameter to specify an AWS Key Pair that can be used when connecting to the instance.

To do so, first find the instance id from the AWS console for the WordPress server.

Then, from the computer that should connect to the instance, run the following:

```
aws ssm start-session \
  --target i-xxxxxxxxxxxxxxxx \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["22"],"localPortNumber":["2222"]}'
```

Replace 'i-xxxxxxxxxxxxxxxx' with the instance id from the console.

Then, configure an SFTP client with:

* Protocol: SFTP
* Hostname: 127.0.0.1
* Port: 2222
* Username: admin
* Auth Method: Public Key - select the PEM file from the Key Pair indicated in the `AsgKeyName` parameter

#### Native SFTP

Alternatively, if you set the `EnableSftp` parameter to `"true"`, the stack will create a Network Load Balancer (NLB) listening on port 22. This NLB routes SFTP traffic to a restricted `wordpress` user chrooted into WordPress directory, using the same public key that was passed in the `AsgKeyName` parameter.

After the stack deploys, check the `SftpEndpoint` output in CloudFormation. You can then connect with:
```
sftp -i /path/to/your-key-file wordpress@<SftpEndpoint>
```
Replace `<SftpEndpoint>` with the DNS name from the CloudFormation output.

WordPress (running as `www-data`) can only update or remove uploaded plugins and themes if they are group-writable. WinSCP and FileZilla uploads are group-writable by default. The OpenSSH `sftp` command keeps your local permissions, so before uploading a plugin or theme folder with `put -r`, run `chmod -R g+w <folder>` locally.

## Stack Infrastructure

![Topology Diagram](docs/oe-wordpress-diagram-3.0.0.png)

## Developer Setup

We are following the [3 Musketeers](https://3musketeers.io/) pattern for project layout / setup.

First, install [Docker](https://www.docker.com/), [Docker Compose](https://docs.docker.com/compose/), and [Make](https://www.gnu.org/software/make/).

Then run `make update-common` to fetch the shared Make commands. Inspect the `Makefile` and `common.mk` files to see additional commands.

## Feedback

To post feedback, submit feature ideas, or report bugs, use the [Issues section](https://github.com/ordinaryexperts/aws-marketplace-oe-patterns-wordpress/issues) of this GitHub repo.
