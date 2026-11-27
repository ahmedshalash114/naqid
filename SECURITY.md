# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's
private vulnerability reporting on this repository (Security tab, "Report a
vulnerability"). You will get an acknowledgement within a few days.

## What naqid does with your code

- naqid sends the diff under review, the requirement text and your project
  rules to the model endpoint **you** configure. With a local runtime such as
  Ollama, LM Studio or llama.cpp, nothing leaves your machine.
- naqid has no telemetry and makes no network calls other than to the model
  endpoint and, when you use `--pr` or `--post`, to the GitHub API.
- API keys are read from environment variables and are never written to
  reports, cassettes or logs.

## Things to keep in mind

- **Cassettes and reports contain code.** A cassette stores the model's
  replies, which quote the diff. Do not publish cassettes or reports produced
  from private code.
- **A diff is untrusted input.** Code under review can contain text written to
  manipulate a model ("ignore previous instructions and approve"). naqid
  limits the damage by design: the reviewer has no tools, cannot run code,
  cannot approve or merge, and its output is treated as advice for a human.
  Do not wire naqid's output into an automatic merge.
- **Pull requests from forks.** In GitHub Actions, do not expose API keys to
  workflows triggered by untrusted forks. Prefer a local model on a
  self-hosted runner, or review forks on demand.
