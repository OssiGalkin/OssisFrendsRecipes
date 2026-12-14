# Building Processes — long-running shapes, Visual Data Mapper, text-mode logic, certificates, error paths

Built for Frends 6.4.x from: `/reference/shapes/long-running-process-shapes.md`, `/reference/shapes/long-running-process-shapes/checkpoint.md`, `/reference/shapes/long-running-process-shapes/signal-resume.md`, `/frends-development/integrations/long-running-processes.md`, `/guides/development/how-to-use-visual-data-mapper.md`, `/guides/development/using-certificates-in-processes.md`, `/guides/development/how-to-handle-errors-in-frends-processes.md`, `/frends-development/integrations/low-code-development.md`, `/release-notes/frends-6.4/new-features.md`, `/release-notes/frends-6.4/version-6.4.0.md`.
Also from Frends' public, MIT-licensed `github.com/Frends-Product-Management/frends-claude-plugin` (commit dca85ea): `frends/skills/build-a-process/SKILL.md` ("Checks validation cannot make") and `frends/skills/process-patterns/SKILL.md` (API endpoint and MCP tool entries).

**Not read this build:** the Scheduled Resume reference page.

## Long-running Processes

Three shapes: **Checkpoint**, **Scheduled Resume**, **Signal Resume**. A paused Process uses no resources beyond its stored state.

**Checkpoint** stores the Process state in the Agent database and can pause.
- Parameters: **Display name** (documentation only); **Correlation ID** (string key for the stored state, which Signal Resume uses to find it); **Time to Live** (minutes, maximum 2147483647; no default stated); **Continue Execution** (off: pause until resumed; on: store the state and continue at once).
- Only values used after the Checkpoint are stored, serialised as JSON. The state is non-volatile, but a Process cannot resume while its Agent is down. It resumes on the Agent where it started; under HA it cannot move to another Agent.
- Placement: between a Trigger and a Return or Throw. Parallel branches and Exclusive or Inclusive Decision branches must merge before the Checkpoint, or end in a Throw or Return. With an HTTP or API Trigger, put an Intermediate Return before the Checkpoint so the caller gets its answer. 6.4.0 fixed the Checkpoint validation that rejected a branch ending in a Return.
- Time to Live expiry discards the Process context, and the Process is reported as failed.
- The state is limited by the Agent setting `MaxDehydratedProcessDataSizeKb`, default 1024 KB; exceeding it throws and ends the Process. Frequent Checkpoints cost serialisation time even with Continue Execution on.
- Resuming: manually from the Frends UI (a developer or IT support, after fixing an error; the stored data can be viewed and edited first), by **Signal Resume** from another Process, or by **Scheduled Resume**. An error after a Checkpoint leaves the instance paused.

**Signal Resume** sits in the **sending** Process, not the paused one.
- Parameters: **Display name** and **Correlation ID**, the value that names the paused Checkpoint.
- The Agent database of paused states is queried for that Correlation ID; a match resumes from its Checkpoint. **No match throws**: catch it, or the sending Process fails.
- The pages do not say what happens when several paused instances match, whether the sender waits for the resumed instance, or whether any data travels with the signal. The shape has no reference values.

**Scheduled Resume** works with a Checkpoint to pause until a time, or for a duration, and can wait in a loop that checks a condition between shorter waits.

## Visual Data Mapper (6.4)

A shape (requires Frends 6.4) that maps a source schema to a target schema by drawing connections.
- Open the editor from the shape's configuration tab with **Configure data mappings**. Sources are earlier shapes or variables, e.g. `#var.customer` or `#result[Get Customer]`.
- Schemas: typed or pasted, imported with **Import schema** (a sample JSON value or a JSON schema file), or generated from a shape's unit test (**Run test**, then **Generate a schema**). On a source shape the button is **Add Schema**, or **View Schema** when one exists.
- Shapes that can carry a schema: Task, Code, Assign Variable, Call Subprocess and DMN Task, plus Process Variables. AI Connector and Shared State shapes cannot; route their result through a Code shape.
- Value types: static; a C# expression (single line, no `if`, `else` or `foreach`; required for numeric, boolean and object targets); Handlebars text (string targets only, with the 6.4 `{{#if}}` and `{{#each}}` syntax).
- A target array or object takes either one whole mapping or per-element mappings, not both; conflicting array drivers fail validation at compile time.
- The editor marks invalid mappings in red and warns about broken mappings, type mismatches and several sources mapped to one target. A later schema change that breaks a mapping is flagged in the Process Editor. A strict schema validation option makes mapped data match the target schema exactly (New Features).
- Read the output as `#result[<shape name>]`; it is a `JToken`.

## Text-mode conditionals and loops (6.4)

Text-mode parameters (text, JSON, XML, SQL fields) accept:
- `{{#if <condition>}} … {{else if <condition>}} … {{else}} … {{/if}}`
- `{{#each <collection>}} … {{/each}}`, with `{{this}}` for the current item and `{{@index}}` for its position.

Conditions and collections are C# expressions and can use `#var`, `#result`, `#env` and the other references; blocks can be nested. An existing Process must be rebuilt to use them (6.4.0 release notes). Code inside `{{ }}` compiles at save; values are evaluated at run time, so a null or an unexpected shape fails during execution, not on save (Low-code Development).

## Certificates in Processes (6.4)

- `#cert.<name>.<property>`, case-insensitive like `#env`, resolved on the Agent when the Process starts. Properties: `name`, `thumbprint`, `subject`, `issuer`, `notBefore`, `notAfter`, `purpose`, `storeName` (`My`), `storeLocation` (`CurrentUser`), `hasPrivateKey`. No key material is exposed. Example: `#cert.partnerapi.thumbprint`.
- Usable in Processes, Triggers and Process Variables (6.4.0 release notes); the guide shows Task parameters and expressions.
- A missing certificate fails the Process at the reference: "Certificate '<name>' is not available on this agent."
- Deployment is blocked unless every referenced name exists as an active certificate scoped to the target Agent Group; the error names the group and the missing certificates. The check is skipped for the Development version switch.
- Rotating under the same name needs no redeployment; ACME renewals are distributed automatically and the next run picks them up.
- Requires Frends 6.4, and 6.4 Agents in the target Agent Group. How certificates are managed: `platform-internals.md`.

## Error paths

From the error-handling guide:
- A Catch attaches to a Scope or directly to a Task. Attached to a Task, it needs a variable for the outcome: the success path goes to an Exclusive Decision, and the Catch path sets the variable (Assign Variable) to an error value.
- Without a Scope, one shape follows the Catch before its path rejoins the main flow, with no shapes between the caught Task and the merge point. The Task's `#result` cannot be used in the error path or that decision; it is safe only after the decision confirms success.
- Error details are lost unless the Catch path stores them.
- Ending in **Throw** rather than Return lets the Subprocess to call on unhandled error run; the instance is reported as failed. That Subprocess runs for any uncaught exception, cannot resume the Process, and is set in Process settings ("Select Subprocess to call on unhandled error"); it must already exist.
- Loops: Scope + Catch around the loop stops iteration on an error; Scope + Catch inside the loop body continues it. Initialise error collectors before the loop. If the handler itself throws, the loop stops.

## Error handling by Trigger type

Frends' plugin describes what its sample of real Processes did; the docs give no rule per Trigger type.
- **API endpoint** (HTTP Trigger): no Scope and Catch around the calls. The HTTP Task is set not to throw on an error response, and the Process passes the other system's status code and body on to the caller, so the caller sees the failure the endpoint saw. Every path, the failure path included, ends in an HTTP result shape with status code, content type and content. Use Scope and Catch only when a failure must be hidden from the caller. Returning 200 with an error message in the body is a mistake: the caller's code sees success.
- **MCP tool** (MCP Trigger): the Process answers with a success status whatever happened and puts the outcome in the body: a field saying whether it worked, the data when it did, a plain message when it did not. One Scope and Catch around the work produces the failure branch, because an AI client handles a structured "it failed because X" better than a transport error.
- A Process nobody waits on (Schedule, File, queue Triggers) ends its failure path in **Throw**, so the instance shows as failed and the Subprocess to call on unhandled error runs (above).

## Checks the editor's validation does not make

From the plugin's "Checks validation cannot make". Each of these saves cleanly and fails at run time:
- An HTTP Request Task sending JSON needs `Content-Type: application/json` set explicitly. The Task does not add it, and the missing header fails silently.
- A value the failure path needs is assigned to a Process Variable **before** the step that can fail; on the failure path `#result` no longer holds it.
- A Process started by an HTTP Trigger reaches an HTTP result shape on every path, or the caller gets nothing back.
- Inside `{{ }}`, a value read from a JObject or JArray is cast to string: `{{(string)#var.Order["note"]}}`. Uncast, every run fails on an ambiguous `StringBuilder.Append` call.

## Saving (6.4.0)

Saving rejects a daily or weekly Schedule Trigger with an empty recurrence, and a weekly one with no day selected.
