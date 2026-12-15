# Shape reference export, Frends 6.3.2

One ProcessExport made by hand in the Frends 6.3.2 Process Editor
(`FrendsVersion` 6.3.2.5628, `ProcessExecutionVersion` 6.3.6, `net10.0`):
`shapes-6.3.json`. It places every shape type, eleven Triggers, artifacts, a
coloured shape and the `#trigger`/`#process` reference list.

Scrubbed before committing: Tenant GUIDs (Process, Subprocess, Task, AI model)
are replaced by `00000000-0000-4000-8000-...` placeholders, one per original
GUID (the AI model by the all-zero GUID, the generator's default model); names, the author, routes and dates are neutral. Nothing else was
changed, so the file is still Frends' own output and the validator must report
nothing on it.

It is the answer key for every construct beyond the public templates. Make a
new one the same way when the Frends version moves.

## Not in the export

These are written the way the Frends 6.3.2 editor writes them:

- **Catch on a Call Subprocess.** The same as a Catch on a Task or a Scope (both
  are in the export). The Call Subprocess (Type 7, `callActivity`) has two
  outgoing flows: one to the next step, one to the Catch (Type 14,
  `intermediateCatchEvent` + `signalEventDefinition`, parameter `expression`
  naming the error variable, e.g. `error`). The Catch flows to exactly one
  handler shape, which rejoins the main path.
- **Subprocess to call on unhandled error.** Not drawn in the BPMN. It is one
  `ElementParameters` entry: Type 18, `Id` `globalErrorHandler`, `Name`
  `GlobalErrorHandler`, `SelectedTypeId` the Subprocess GUID, and `Parameters`
  the Subprocess's parameters in `{"mode", "value"}` form. The Subprocess is
  listed in `UsedSubprocessesJson` (`__localCall`) and `LinkedSubProcess` like
  a called one. When no Call Subprocess shape in the Process uses that
  Subprocess, the handler entry alone is what puts it in those two lists.
- **Scheduled Resume loop.** Checkpoint (Type 24, `intermediateCatchEvent` +
  `messageEventDefinition`; `correlationId`, `ttlMinutes`,
  `continueExecution`) -> Exclusive Decision -> the default ("no") branch to
  Scheduled Resume (Type 25, `intermediateCatchEvent` +
  `timerEventDefinition`; integer `maxIterations` and
  `rehydrationIntervalMinutes`) -> back into the Checkpoint, which therefore
  has two incoming flows. The other branch continues the Process.
- **Service Bus Trigger.** `$type` `ServiceBusTrigger`, config keys in this
  order: `queueName`, `connectionString`, `maxConcurrentMessages`,
  `messagePrefetchCount`, `consumeMessageImmediately`, `reply`, `replyErrors`,
  `replyTo`, `retryMessageProcessingIfExceptionThrown`. With the eleven in the
  export, that makes all twelve Triggers.

# Reference export, Frends 6.4.0

`reference-6.4.json`: one ProcessExport from a Frends 6.4.0 Tenant
(`FrendsVersion` 6.4.0.1164, `ProcessExecutionVersion` 6.4.8, `net10.0`), made
to settle formats the 6.3.2 export does not show:

- `RequiredEnvironmentVariables` and `StaticRequiredEnvironmentVariables`
  filled: `Group.Name` for `#env.Group.Name`, the whole `Group` for dynamic
  access (`#env.Group["key"]`).
- Promoted values: `PromoteResultAs` on a Task, two Type 12 shapes and a Call
  Subprocess, listed in `PromotedResultVariablesJson`; `PromoteResultAs: ""`
  promotes nothing and is not listed.
- Shared State `TryAdd`.
- Two AI Connectors with different models.
- The 6.4 envelope: `StaticRequiredCertificates` and `RequiredCertificates`
  (empty: nothing uses `#cert`).

Scrubbed the same way as the 6.3.2 file: the author is `user@example.com`;
the Process, Task, Subprocess and second AI model GUIDs are
`00000000-0000-4000-8000-00000000064x` placeholders and the first AI model the
all-zero GUID; the Process, Subprocess and Environment Variable group names
are neutral, and `AssemblyName` and `PackageId` follow the new names. Nothing
else was changed.
