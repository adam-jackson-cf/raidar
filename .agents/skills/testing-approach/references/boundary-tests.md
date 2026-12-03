# Boundary tests

- Drive Raidar-owned code through its public boundary and inject collaborators where it crosses into a third-party service, process, or runtime.
- Use T1 to exercise decisions and failure handling with a fake collaborator. Use T2 when the assertion depends on real local Git, a child process, or a repository policy executable. Put Docker-dependent cases in T3.
- Give every real process a positive timeout. Use explicit temporary workspaces, captured output, and exit status to make the failing boundary visible.
- Test wire contracts with representative success and refusal inputs. Preserve the distinction between direct retained evidence and `proxy:` evidence in scorer assertions.
