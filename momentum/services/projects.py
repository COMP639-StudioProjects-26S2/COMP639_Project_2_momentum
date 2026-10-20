"""Project form validation and accessible collection grouping."""


def project_collection_tree(projects):
    """Nest accessible projects beneath their accessible parent projects."""
    projects_by_id = {project["project_id"]: project for project in projects}
    roots = []
    for project in projects:
        project["children"] = []
    for project in projects:
        parent = projects_by_id.get(project.get("parent_project_id"))
        if parent is None or parent is project:
            roots.append(project)
        else:
            parent["children"].append(project)
    return roots


def validate_project_form(form):
    """Validate project fields and return cleaned values and errors."""
    # Treat repeated, leading and trailing whitespace as a single space so
    # visually identical project names are validated consistently.
    name = " ".join(form.get("name", "").split())
    description = form.get("description", "").strip()
    errors = []

    # A project name is required and cannot contain only whitespace.
    if not name:
        errors.append("Enter a project name.")
    elif len(name) > 150:
        errors.append("Project name must be 150 characters or fewer.")

    return {
        "name": name,
        "description": description,
    }, errors
