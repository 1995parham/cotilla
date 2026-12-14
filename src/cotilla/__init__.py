"""cotilla — your Microsoft Teams, read and kept in order from a terminal or an AI agent.

A *cotilla* (Spanish) is the neighbour who knows everyone's business. This one
knows who wrote to you, which alerts fired and what still waits for an answer.

Microsoft Graph refuses the Teams desktop client's token, and many tenants let
only that client through device-code login, so cotilla speaks what the Teams
client itself speaks:

    MSAL (Teams desktop public client, api.spaces.skype.com)  ->  authsvc /authz
    -> skype token + regional chat service                     ->  chatsvc conversations
    -> chatsvcagg (CSA) for sidebar sections and the teams list
    -> NSS for channel notification settings
    -> AMS (asyncgw) for inline images and group pictures
    -> Graph (OneDrive) for the files of a chat, which live in the sender's OneDrive

These are the endpoints of the Teams web client, not a published API: they can
change without notice, and cotilla signs in as the Teams client. Use cotilla on
your own account only; the README's "Disclaimer" section says what that means.

Configuration is environment only, and nothing personal lives in the code: `cotilla.config`
lists the variables.

Keep COTILLA_TOKEN out of any public repository: it is a refresh token for the
whole account. Every write is a dry run unless --yes (CLI) or yes=true (MCP) is
given, and over MCP it also needs the user's approval: by elicitation, or by the
dry run's confirm token. The README's "Safety model" section has the details.
"""

from importlib.metadata import version

__version__ = version("cotilla")
