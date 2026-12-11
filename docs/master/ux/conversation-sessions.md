# Conversation Sessions

Current-state UX for the conversation-session surface: the Sessions tab on a conversation agent
type, the chat header, and the shared activity and resume vocabulary. The chat surface, activity
indicator and resume/intervention states are demonstrated on
[`prototype/modules/chat.html`](prototype/modules/chat.html).

## What a session is

A conversation agent works in a **session** — one ongoing exchange for one intent, with its own
title and lifecycle. A session can be resumed from where it stopped, or ended and archived when the
work is done. Every conversation belongs to exactly one session, and the same session is visible
from the agent type, the chat surface and the execution history.

## Sessions tab

A conversation agent type shows a **Sessions** tab alongside its other detail tabs.
Non-conversation agent types have no Sessions tab, because they run as discrete executions rather
than conversations.

The tab lists sessions with **Title**, **Status**, **Turn**, **Last active** and row actions:

- **Title** is generated from the conversation once the first message has been processed; until then
  it reads *Untitled*.
- **Status** is *Active*, *Closed* or *Archived*.
- **Turn** uses the shared resume vocabulary below.
- **Last active** is a relative timestamp.

**Start New Conversation** is the primary action. Opening a session title or choosing **Resume**
opens the chat with the full history loaded. **End** and **Archive** ask for confirmation, then
update the session and refresh the list. When there are no sessions yet, the tab shows a
conversation-bubble empty state with a single **Start New Conversation** action.

## Chat header

The chat header carries the session context: a back action to the agent type, the live session
title (*Untitled* until the first message has been processed), the session status badge, and an
actions menu with **End Session** and **Archive Session**. The title updates as the conversation
progresses, without leaving the page.

## One activity indicator

A turn always shows **one** activity indicator while it is live — *thinking*, *using a tool*,
*delegating*, *waiting*, or *waiting for your input*. When the turn ends, the same indicator becomes
the terminal label: *finished*, *failed* or *timed out*. It is never left spinning, and a reload or
reconnect restores the persisted state, so the conversation never opens on an empty window.

When a turn pauses for a person, the indicator switches to **Waiting for your input** in place; there
is no blank gap between the agent's message and the request for input.

## Resume vocabulary

The Sessions tab and the chat header share one vocabulary:

| State | Meaning |
|---|---|
| **Waiting for your input** | The turn is paused and still answerable. |
| **Resumed · continuing** | The turn has been picked up and is running again. |
| **Resolved** | The pause has been answered and the turn has completed. |
| **No longer resumable** | The pause can no longer be answered. |

**Waiting for your input** appears only while the pause is still answerable, so the badge and the
ability to respond never disagree. A paused turn that can no longer be resumed shows one
reason-specific terminal card — *expired*, pause point lost, or stopped unexpectedly — stating what
happened, what was not written, and the next step, with **Reevaluate again** and **Dismiss**. It is
never a generic timeout message.

## Agent executions

Execution history gives conversation agents a **Session** column holding the linked session title,
which opens the conversation. Non-conversation agents show **—**, because there is no session to
open.

## Related

- [Agent Session Log UI](agent-session-log-ui.md) — how an execution log presents the same activity
  state alongside identity, plan, model and results.
- [`prototype/modules/chat.html`](prototype/modules/chat.html) — chat, activity, resume and
  intervention screens.
