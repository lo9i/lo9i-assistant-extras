---
name: projects
description: The user's code projects, with the projects MCP server - what they are, where each one lives, its git state, and working on one. Use it for anything about "my projects", adding, listing, editing or removing a project, a project's status, and "work on <project>" (or a change, bug or feature in one).
---

The list lives in the `projects` MCP server; its tools are named `mcp__projects__<tool>`. The user also sees, edits and starts work on it on the Projects page. If they aren't there, the server is turned off: the user turns it on in Plugins.

## The model

A project has a unique `name`, its local folder (`path`, which must exist), and optionally a git `remote` (read from `origin` when not given), a `description` and the `host` it deploys to (a name from the hosts plugin, when installed).

## How to work

- Find a project with `get_project` when the user names it; when their words don't match a name exactly, `find_project`, and ask if several fit.
- Adding: `add_project` with a name and the folder's absolute path (`~` works). Editing: `update_project` (`new_name` renames, `clear` empties a field). `remove_project` only forgets the project; say so, its files stay.
- "How's X?": `project_status` — branch, ahead/behind its upstream, uncommitted changes, last commit.

## Work on a project

1. Look it up, then show `project_status` in a few lines, so the user sees where it stands (uncommitted changes, behind its upstream).
2. Hand the coding to Claude Code: `start_task` with `agent: "claude-code"`, `repository` set to the project's `path`, a `title` starting with the project's name, and a whole brief (goal, constraints, how to check it, what to report; no commits or pushes unless the user asked).
3. One project per conversation: started from the inbox, the task moves to a conversation of its own. In a conversation already about another project, don't start it there: ask the user to ask from the inbox or a new conversation. Continue work on the same project with `follow_up_of`.
