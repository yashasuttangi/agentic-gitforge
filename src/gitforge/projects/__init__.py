"""Projects: repos GitForge works on, registered by name (DEVELOPMENT.md §8, phase 7).

``gitforge project add <github-url>`` clones into ``~/.gitforge/projects/<name>``;
``gitforge project add <path>`` registers an existing clone. Each project keeps its settings in
``<repo>/.gitforge/project.yaml``: the run-file keys except ``agents`` (whose agents come from
an issue's plan), plus ``github: owner/repo`` for issues and pull requests.
"""
