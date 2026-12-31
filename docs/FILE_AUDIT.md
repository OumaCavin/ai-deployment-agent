# The audit of the files

A check of every tracked file of the repository, what was found in it and what
was done about it. The audit ran against the `main` branch after the
delivery of the agent was added, and it covers the agent repository and the
application repository it deploys.

## The agent repository

| File | Finding | What was done |
| --- | --- | --- |
| README.md | the badge of the test suite said 611 passed, and the suite holds 672 | the badge states 672 |
| README.md | the repository had no badge of the pipelines it runs | the badges of the integration pipeline and of the delivery pipeline were added |
| README.md | the layout of the source and the layout of the workspace artifacts were drawn as text trees | both are Mermaid diagrams now, and both carry a raw source in `docs/diagrams` |
| README.md | the list of the key diagrams named 18 of the 34 diagrams | the list names every diagram of the repository |
| README.md | the delivery of the agent was not described anywhere | the section "Continuous delivery" describes the two pipelines, the approval and the image |
| docs/ARCHITECTURE.md | the index named 29 of the 34 diagrams | the index names every diagram, and the delivery views are embedded |
| scripts/check_repo_hygiene.py | the scan of the tracked files skipped the diagrams, because `.mmd` was not a suffix it read | the suffix is in the list, so a diagram is read for the forbidden strings and for characters outside Latin |
| — | the repository had no pipeline of any kind | `.github/workflows/ci.yml`, `Dockerfile`, `.dockerignore`, `azure-pipelines.yml` and `deploy/kubernetes` were added |

## The application repository

| File | Finding | What was done |
| --- | --- | --- |
| index.html, demo.html, 404.html | the typeface came from a third party stylesheet that sat on the critical path | the font is served from the repository and preloaded |
| scripts/main.js | the handler of the quiz read a variable that was never declared, so every answer threw and no answer was recorded | the parameter is bound and the answers are saved |
| index.html | the drop zone carried the role and the keyboard handler of a button, and the file input had no label | the zone is labelled and the control is the file input |
| index.html, demo.html | the order of the headings and the contrast of the dark theme failed WCAG 2.2 AA | the headings were corrected, and a token of its own was added for the text of the brand colour |
| styles/components.css | the result cards arrived all at once | the cards are revealed in stages, and the motion is skipped when the reader asked for less of it |
| scripts/build.js | the artifact carried the documentation and the screenshots with it | the artifact is 679 KB instead of 5 MB |
| sw.js | the cached shell did not hold the new stylesheet and the font | the shell holds them and the cache moved to version 4 |
| package.json | there was no command that served the built artifact | `prestart` builds it and `start` serves it |
| docs/SCREENSHOTS.md | it named a capture of a tunnel that is gone | the entry was removed and the gallery holds the live deployment |
| README.md | the gallery was described as twenty-four captures | it states the number the gallery holds |

## What was checked and found to be correct

- Every link of the documentation of both repositories resolves to a file that
  exists. The validator of the diagrams reads the links of the README and of
  the files of `docs`, and it reports every diagram that is not named by a
  file.
- Every embedded Mermaid block of the documentation is the source of a file
  in `docs/diagrams`, so a diagram and its raw source cannot drift apart.
- The rules of the application repository pass: the identifiers of the HTML
  are unique, every local link resolves, every `.mmd` file starts with a
  Mermaid keyword, and the commits follow the required format.
- The suite of the agent holds 672 checks and all of them pass.
