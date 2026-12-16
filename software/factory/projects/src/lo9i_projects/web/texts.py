"""The page's words in English and Spanish, the languages of lo9i's apps. lo9i gives the app's language in the
page's first address (?lang=es); app.py keeps it in a cookie for the next requests, which come without it."""

from datetime import UTC, datetime

LANGUAGES = ("en", "es")

TEXTS = {
    "en": {
        "title": "Projects",
        "count_one": "1 project",
        "count_other": "{n} projects",
        "add": "+ Add",
        "name": "Name",
        "folder": "Folder",
        "branch": "Branch",
        "changes": "Changes",
        "last_commit": "Last commit",
        "your_projects": "Your projects",
        "dblclick_hint": "Double-click one to see its details and tickets.",
        "pick_hint": "Pick a project to see its details.",
        "uncommitted_one": "1 uncommitted change",
        "uncommitted_other": "{n} uncommitted changes",
        "remote": "Git remote",
        "description": "Description",
        "remote_hint": "read from origin when empty",
        "github_repo": "GitHub repo",
        "github_hint": "read from the remote when empty",
        "jira_project": "Jira project",
        "github": "GitHub",
        "jira": "Jira",
        "github_issues": "{repo}'s issues on GitHub",
        "jira_board": "The {project} project in Jira",
        "jira_no_site": "Set the Jira site in this plugin's settings (Plugins) to link it.",
        "bad_github": "{value} isn't a GitHub repository: give it as owner/repo.",
        "bad_jira": "{value} isn't a Jira project key, such as BACK, or a link to the project.",
        "add_which": "Add",
        "add_existing": "Existing repo",
        "add_existing_hint": "A git repository already on this Mac",
        "add_new": "New project",
        "add_new_hint": "A new folder with git init, local only",
        "change": "Change",
        "choose": "Choose",
        "edit_title": "Edit {name}",
        "add_title": "Add a project",
        "optional": "(optional)",
        "gone": "That project isn't in the list any more. Reload the page.",
        "not_repo": "{path} isn't a git repository.",
        "pick_outside": "Open this page in lo9i to pick a folder.",
        "parent": "Parent folder",
        "creates": "Creates the folder and runs git init in it. No remote.",
        "create": "Create",
        "bad_name": "The name is a folder's: no / and not starting with a dot.",
        "exists": "{path} already exists.",
        "save": "Save",
        "cancel": "Cancel",
        "edit": "Edit",
        "remove": "Remove",
        "remove_ask": "Forget it? Its files stay.",
        "work": "Work on it",
        "work_hint": "A new conversation with Claude Code working in {folder}",
        "work_outside": "Open this page in lo9i to work on a project.",
        "clean": "clean",
        "changed_one": "1 changed",
        "changed_other": "{n} changed",
        "ahead": "{n} ahead of {upstream}",
        "behind": "{n} behind {upstream}",
        "detached": "detached",
        "no_commits": "no commits",
        "not_git": "not a git repository",
        "empty": "No projects yet. Add one with the button above, or ask the assistant.",
        "need_name": "A project needs a name.",
        "no_folder": "There's no folder at {path}.",
        "taken": "There's already a project named {name}.",
        "details": "Details",
        "details_hint": "The picked project's page, with its open tickets",
        "open_tickets": "Open tickets",
        "tickets_hint": "Click one to work on it.",
        "tickets_none_linked": "Not linked to GitHub or Jira.",
        "tickets_link_hint": (
            "Link this project to its GitHub repo or Jira project (Edit, on Projects) to see its open tickets here."
        ),
        "tracker": "Tracker",
        "tickets_count_one": "1 open ticket",
        "tickets_count_other": "{n} open tickets",
        "ticket_key": "Ticket",
        "ticket_title": "Title",
        "open_prs": "Open PRs",
        "prs_hint": "Click one to open it on GitHub.",
        "prs_scope": "Whose pull requests",
        "pr_key": "PR",
        "author": "Author",
        "draft": "Draft",
        "prs_count_one": "1 open pull request",
        "prs_count_other": "{n} open pull requests",
        "prs_loading": "Reading GitHub…",
        "prs_empty": "No open pull requests.",
        "prs_empty_mine": "No open pull requests of yours. All shows the rest.",
        "labels": "Labels",
        "status": "Status",
        "assignee": "Assignee",
        "updated": "Updated",
        "tickets_loading": "Reading {tracker}…",
        "tickets_empty": "No open tickets on {tracker}.",
        "tickets_empty_mine": "No open tickets assigned to you on {tracker}. All shows the rest.",
        "tickets_search": "Search {tracker}",
        "tickets_no_match": "No tickets match.",
        "scope": "Whose tickets",
        "scope_mine": "Mine",
        "scope_all": "All",
        "tickets_need_lo9i": "Update lo9i to see tickets here: this version can't read other plugins for a page.",
        "tickets_no_plugin": "Install and turn on the {tracker} plugin (Plugins) to see its tickets here.",
        "tickets_failed": "{tracker} couldn't be read: {why}",
        "error": "Something went wrong",
        "now": "just now",
        "minutes": "{n} min ago",
        "hours": "{n} h ago",
        "yesterday": "yesterday",
        "days": "{n} days ago",
        "months": "{n} months ago",
        "years": "{n} years ago",
    },
    "es": {
        "title": "Proyectos",
        "count_one": "1 proyecto",
        "count_other": "{n} proyectos",
        "add": "+ Agregar",
        "name": "Nombre",
        "folder": "Carpeta",
        "branch": "Rama",
        "changes": "Cambios",
        "last_commit": "Último commit",
        "your_projects": "Tus proyectos",
        "dblclick_hint": "Doble clic en uno para ver sus detalles y tickets.",
        "pick_hint": "Elige un proyecto para ver sus detalles.",
        "uncommitted_one": "1 cambio sin commit",
        "uncommitted_other": "{n} cambios sin commit",
        "remote": "Remoto git",
        "description": "Descripción",
        "remote_hint": "se lee de origin si queda vacío",
        "github_repo": "Repo de GitHub",
        "github_hint": "se lee del remoto si queda vacío",
        "jira_project": "Proyecto de Jira",
        "github": "GitHub",
        "jira": "Jira",
        "github_issues": "Las incidencias de {repo} en GitHub",
        "jira_board": "El proyecto {project} en Jira",
        "jira_no_site": "Configura el sitio de Jira en los ajustes de este plugin (Plugins) para enlazarlo.",
        "bad_github": "{value} no es un repositorio de GitHub: escríbelo como dueño/repo.",
        "bad_jira": "{value} no es una clave de proyecto de Jira, como BACK, ni un enlace al proyecto.",
        "add_which": "Agregar",
        "add_existing": "Repo existente",
        "add_existing_hint": "Un repositorio git que ya está en esta Mac",
        "add_new": "Proyecto nuevo",
        "add_new_hint": "Una carpeta nueva con git init, solo local",
        "change": "Cambiar",
        "choose": "Elegir",
        "edit_title": "Editar {name}",
        "add_title": "Agregar un proyecto",
        "optional": "(opcional)",
        "gone": "Ese proyecto ya no está en la lista. Vuelve a cargar la página.",
        "not_repo": "{path} no es un repositorio git.",
        "pick_outside": "Abre esta página en lo9i para elegir una carpeta.",
        "parent": "Carpeta padre",
        "creates": "Crea la carpeta y ejecuta git init en ella. Sin remoto.",
        "create": "Crear",
        "bad_name": "El nombre es el de una carpeta: sin / y sin empezar con un punto.",
        "exists": "{path} ya existe.",
        "save": "Guardar",
        "cancel": "Cancelar",
        "edit": "Editar",
        "remove": "Quitar",
        "remove_ask": "¿Olvidarlo? Sus archivos quedan.",
        "work": "Trabajar en él",
        "work_hint": "Una conversación nueva con Claude Code trabajando en {folder}",
        "work_outside": "Abre esta página en lo9i para trabajar en un proyecto.",
        "clean": "limpio",
        "changed_one": "1 cambio",
        "changed_other": "{n} cambios",
        "ahead": "{n} adelante de {upstream}",
        "behind": "{n} atrás de {upstream}",
        "detached": "sin rama",
        "no_commits": "sin commits",
        "not_git": "no es un repositorio git",
        "empty": "Todavía no hay proyectos. Agrega uno con el botón de arriba, o pídeselo al asistente.",
        "need_name": "Un proyecto necesita un nombre.",
        "no_folder": "No hay ninguna carpeta en {path}.",
        "taken": "Ya hay un proyecto llamado {name}.",
        "details": "Detalles",
        "details_hint": "La página del proyecto elegido, con sus tickets abiertos",
        "open_tickets": "Tickets abiertos",
        "tickets_hint": "Haz clic en uno para trabajar en él.",
        "tickets_none_linked": "Sin enlace a GitHub ni a Jira.",
        "tickets_link_hint": (
            "Enlaza este proyecto con su repo de GitHub o su proyecto de Jira (Editar, en Proyectos) para ver aquí sus "
            "tickets abiertos."
        ),
        "tracker": "Gestor",
        "tickets_count_one": "1 ticket abierto",
        "tickets_count_other": "{n} tickets abiertos",
        "ticket_key": "Ticket",
        "ticket_title": "Título",
        "open_prs": "PRs abiertos",
        "prs_hint": "Haz clic en uno para abrirlo en GitHub.",
        "prs_scope": "De quién",
        "pr_key": "PR",
        "author": "Autor",
        "draft": "Borrador",
        "prs_count_one": "1 pull request abierto",
        "prs_count_other": "{n} pull requests abiertos",
        "prs_loading": "Leyendo GitHub…",
        "prs_empty": "No hay pull requests abiertos.",
        "prs_empty_mine": "No tienes pull requests abiertos. Todos muestra el resto.",
        "labels": "Etiquetas",
        "status": "Estado",
        "assignee": "Asignado a",
        "updated": "Actualizado",
        "tickets_loading": "Leyendo {tracker}…",
        "tickets_empty": "No hay tickets abiertos en {tracker}.",
        "tickets_empty_mine": "No tienes tickets abiertos asignados en {tracker}. Todos muestra el resto.",
        "tickets_search": "Buscar en {tracker}",
        "tickets_no_match": "Ningún ticket coincide.",
        "scope": "De quién",
        "scope_mine": "Míos",
        "scope_all": "Todos",
        "tickets_need_lo9i": (
            "Actualiza lo9i para ver aquí los tickets: esta versión no puede leer otros plugins para una página."
        ),
        "tickets_no_plugin": "Instala y activa el plugin de {tracker} (Plugins) para ver aquí sus tickets.",
        "tickets_failed": "No se pudo leer {tracker}: {why}",
        "error": "Algo salió mal",
        "now": "ahora",
        "minutes": "hace {n} min",
        "hours": "hace {n} h",
        "yesterday": "ayer",
        "days": "hace {n} días",
        "months": "hace {n} meses",
        "years": "hace {n} años",
    },
}


def language(asked: str | None) -> str:
    return asked if asked in LANGUAGES else "en"


class Words:
    """The page's words in one language, for the templates: t("key", n=2)."""

    def __init__(self, lang: str) -> None:
        self.lang = language(lang)
        self._texts = TEXTS[self.lang]

    def __call__(self, key: str, **values) -> str:
        return self._texts[key].format(**values)

    def count(self, key: str, n: int) -> str:
        """`key`_one or `key`_other, by n."""
        return self(f"{key}_{'one' if n == 1 else 'other'}", n=n)

    def ago(self, when: str, now: datetime | None = None) -> str:
        """An ISO time as how long ago it was: "3 days ago", "hace 3 días"."""
        then = datetime.fromisoformat(when)
        seconds = ((now or datetime.now(UTC)) - then).total_seconds()
        minutes, hours, days = seconds / 60, seconds / 3600, seconds / 86400
        if minutes < 1:
            return self("now")
        if hours < 1:
            return self("minutes", n=int(minutes))
        if days < 1:
            return self("hours", n=int(hours))
        if days < 2:
            return self("yesterday")
        if days < 60:
            return self("days", n=int(days))
        if days < 730:
            return self("months", n=int(days / 30.4))
        return self("years", n=int(days / 365.25))
