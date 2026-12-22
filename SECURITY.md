# Security policy

cotilla holds a refresh token for a whole Microsoft 365 account and sends messages in its owner's name, so a flaw in it can leak a login or put words in someone's mouth. Please report one privately, and give us the time to fix it before you tell anyone else.

## Reporting a vulnerability

Report it through GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**, or go straight to <https://github.com/1995parham/cotilla/security/advisories/new>. Do not open a public issue, a pull request or a discussion for it.

Say what an attacker can do, the steps that show it, the cotilla version (`cotilla --version`), your operating system and your Python version. Never send a real token, a token cache, a conversation id, a tenant id or a message from a real chat: an invented example shows the problem just as well.

The maintainer aims to answer within seven days. When the report is confirmed, the fix is released as soon as it is ready, and the advisory names you unless you ask it not to.

## Supported versions

Only the latest minor release gets security fixes. Upgrade to it before you report, and say so when a problem is only in an older version.

## Scope

These are in scope:

- **The token cache and the skype token.** Anything that lets another local user read them, that writes them with a wider mode than 0600, that leaves them in a file while `COTILLA_KEYCHAIN` is on, that keeps them after a `cotilla logout` which reported success, or that sends the skype token to a host other than the chat service's, the Teams media store's (AMS) or the notification service's (NSS).
- **The write guard.** A way for an agent to send, react, edit, delete, join a channel or open a chat without the user's approval: around the dry run, the `confirm` token that binds a preview to its target and its exact content, MCP elicitation, or `COTILLA_READONLY`.
- **The upload path.** A way for the MCP server to send a file from outside `COTILLA_UPLOAD_DIR`, through a relative path, a symlink or a race, or to send any image when the setting is unset.
- **Prompt injection through message text.** Text in a chat that makes cotilla itself, rather than the agent that reads it, do something the user did not ask for, or that reaches the user's approval prompt in a misleading form.
- **The packaging and the release.** A dependency, a workflow or a build step that could ship code nobody reviewed.

These are out of scope:

- An agent that follows instructions it read in a message, when cotilla still asked the user before any write. The tool descriptions mark message text as untrusted; what the agent does with it is the agent's and its client's business.
- Microsoft's own services, and what an organisation's administrators can see of a sign-in. Report a flaw in Teams to Microsoft.
- Anything that needs the attacker to have the user's token cache already: that is the whole account.
- A program that already runs as the user: it can read a token file, and with `COTILLA_KEYCHAIN` a script run by the same Python interpreter can read the Keychain items.
- A change on Microsoft's side that makes a route stop working. Open an ordinary issue for that.
