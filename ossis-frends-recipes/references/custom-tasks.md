# Creating Custom Tasks (C# / .NET)

**Built for Frends 6.3.x** from `/tasks/task-guides/creating-custom-tasks` (full read), `/tasks/task-guides/frends-official-task-development-guidelines` and `/management-and-operations/task-management` (search excerpts). The template sections are read from the public, MIT-licensed `github.com/FrendsPlatform/FrendsTasks` (commit 83f9336, template version 2.2.0): `FrendsTaskTemplate/` (README, CHANGELOG, the `Party.Echo.Execute` project), `harmonization_rules.md` and `FrendsTaskAnalyzers/FrendsTaskAnalyzers/AnalyzerReleases.Shipped.md`.

- The custom-task page calls it the **".NET 8 Task template"** and links the monorepo folder `github.com/FrendsPlatform/FrendsTasks/tree/main/FrendsTaskTemplate`. The official guidelines page still links the old `FrendsPlatform/FrendsTaskTemplate` repo; the custom-task page is the newer link.
- **Target framework.** The template's Task project targets **`net8.0`** (minimum .NET SDK 8.0), while Processes compile for .NET 10 from 6.3 (only .NET 10 from 6.4). No page or template file read says the template moved past .NET 8. The guidelines say **target .NET 8 in all new Task development** (.NET 6 only with approval); the same page's sample project file still shows `net6.0`, and the Task Management page still calls .NET 6 and 8 "the latest and default" — dated wording.
- Partner Tasks must not use the `Frends.*` namespace (guidelines, template README). Task parameters and results must not expose third-party classes (guidelines).
- **Companion:** `FrendsTaskSkills/frends-task-creator` in the same repository is an Agent Skill (Claude Code plugin `frends-task-creator@frends-tasks`) that scaffolds from `dotnet new frends-task`, swaps the reserved `Frends.*` prefix for your own, and checks the guidelines. This file does not depend on it.

Primary doc: `https://docs.frends.com/tasks/task-guides/creating-custom-tasks.md` (also `frends-official-task-development-guidelines.md` and `publishing-tasks-to-frends-official-channels.md` in the same folder).

A Custom Task is a .NET class library packed as a NuGet package (.nupkg) and imported via the Tasks admin page in the Control Panel. Use one when no ready-made Task fits and the logic needs third-party libraries that Code Tasks can't load.

## Template

Install and scaffold (template README):

```
dotnet new install frendstasktemplate --nuget-source https://pkgs.dev.azure.com/frends-platform/frends-tasks/_packaging/main/nuget/v3/index.json
dotnet new frends-task -F Company.System.Action -D "Description of the Task"
dotnet new frends-task -h        # help
dotnet new update                # update the template
dotnet new uninstall frendstasktemplate
```

Run it in the Task repository's root. `-F` is the full name `Company.System.Action` (e.g. `Frends.Xml.Write`; `Frends.*` is reserved for official Tasks). The template ships no `.editorconfig`: the README suggests one in a parent folder shared by your repositories.

What it generates for `Party.Echo.Execute`:

| File | Role |
|---|---|
| `Party.Echo.Execute.cs` | `public static class Echo` with `public static Result Execute(...)` |
| `Definitions/Input.cs`, `Connection.cs`, `Options.cs` | the three parameter tabs |
| `Definitions/Result.cs`, `Error.cs` | the result contract |
| `Helpers/ErrorHandler.cs`, `ValidationHandler.cs` | failure and validation handling |
| `Attributes/RequiredIfAttribute.cs` | a custom validation attribute |
| `FrendsTaskMetadata.json`, `migration.json` | packed into the NuGet root |
| `../CHANGELOG.md`, `README.md`, a test project | |

## Task method rules

- A Task is a **public static method with a return value**; non-static or void methods are not discovered, and the same method name has **no overloads** (custom-task page). The template puts it in a static class.
- Method parameters become the Task's UI parameters. Class-typed parameters render as structured groups; keep the hierarchy at most 2 levels deep.
- The template's signature:

```csharp
public static Result Execute(
    [PropertyTab] Input input,
    [PropertyTab] Connection connection,
    [PropertyTab] Options options,
    CancellationToken cancellationToken)
{
    try
    {
        ValidationHandler.Run(input, connection, options);
        cancellationToken.ThrowIfCancellationRequested();
        // ... work
        return new Result { Success = true, Output = output, Error = null };
    }
    catch (Exception ex)
    {
        return ex.Handle(options);
    }
}
```

- **Tabs:** `Input` (essential parameters), `Connection` (connection strings, endpoints, credentials; the template says to remove it when the Task makes no connections), `Options` (additional behaviour). `CancellationToken` comes last; pass it to methods that accept it and check it in long loops. Async `Task<Result>` is fine.
- **`Options` always ends with** `ThrowErrorOnFailure` (bool, default `true`) and `ErrorMessageOnFailure` (string, default empty) — required in official Tasks, as the last two properties (harmonization rules). `ContinueOnFailure` (default `false`) is for Tasks that process batches of files; the template says to remove it otherwise.
- **Result contract:** `Result { bool Success, <outputs>, Error Error }` with `Error { string Message, Exception AdditionalInfo }`; `Error` is null on success. The method's XML `<returns>` describes that shape: `object { bool Success, string Output, object Error { string Message, Exception AdditionalInfo } }`.
- **Failure handling (`ErrorHandler.Handle`):** every catch block returns `ex.Handle(options)`; the harmonization rules call hand-written catch logic next to it the most common mistake. An `OperationCanceledException` is always rethrown. With `ThrowErrorOnFailure` on, the original exception is rethrown — or wrapped in a new exception whose message is `ErrorMessageOnFailure`, when that is set. With it off, the Task returns `Success = false` and `Error.Message` (`"<ErrorMessageOnFailure>: <exception message>"` when the override is set), with the exception in `AdditionalInfo`. In a Process this means: with **Throw error on failure** off, check `#result.Success`, because the shape itself succeeds.
- **Validation (`ValidationHandler.Run`):** runs the DataAnnotations attributes (`[Required]`, `[Range]`, the template's `[RequiredIf]`, …) on every tab object, recursing into nested objects and collections, and throws one `ValidationException` listing all failures. Call it first. The harmonization rules add it only where a parameter carries a validation attribute.

## Parameter attributes (System.ComponentModel / DataAnnotations)

- `[PropertyTab]` on each method parameter makes it a tab (`System.ComponentModel`; no Frends-specific NuGet).
- `[DefaultValue(...)]` — shown in the editor (custom-task page: values are **expressions**, `"true"` for bool, `"\"C:\\Temp\\\""` for a string; the template uses plain values like `[DefaultValue(" ")]` together with `[DisplayFormat(DataFormatString = "Text")]`).
- `[PasswordPropertyText]` — value logged as `<< Secret >>`. Mandatory for secrets.
- `[UIHint(nameof(Other), "", condition1, condition2)]` — show the field only when `Other` has one of the listed values (bool or enum members).
- `[DisplayFormat(DataFormatString = "Json"|"Text"|"Xml"|"Sql"|"Expression")]` — default editor type of the field.
- Every public property has XML docs with a realistic `<example>` value, not `null` or an empty string (harmonization rules).

## Discovery, docs, packaging

- **`FrendsTaskMetadata.json`** whitelists Task methods: `{"Tasks":[{"TaskMethod":"Party.Echo.Execute.Echo.Execute"}]}` (namespace, class, method). The custom-task page says it sits at the **root of the NuGet package**, the guidelines say it **must exist in the Task project folder**: both are right. The template's `.csproj` keeps it in the project folder and packs it with `PackagePath="/"`.
- **`migration.json`**, packed the same way, declares how parameters map between Task versions, seeded with `{"Task": "<name>", "Migrations": [{"Version": "1.0.0", "Description": "", "Migration": []}]}`. Add an entry when a release breaks the parameter contract (frends-task-creator's documentation reference).
- **Analyzers:** the template references `StyleCop.Analyzers` and **`FrendsTaskAnalyzers` `1.*`**. Since FrendsTaskAnalyzers 1.11.0 every rule (FT0001–FT0021: naming, structure, parameters, types, documentation, the metadata file) has **Error** severity, so a convention breach fails the build.
- **XML documentation comments** surface in the Process Editor (`GenerateDocumentationFile` is on in the template). The XML file must be inside the NuGet and named after the package id. Parameter-level comments are checked first, then type-level.
- Package with `dotnet pack`. **Assembly name and package id must be identical** (`Frends.TaskTemplate.dll` ↔ `Frends.TaskTemplate.1.0.0.0.nupkg`). Legacy code sometimes needs nuget.exe + .nuspec.
- Import: Task Management → **Import Task NuGet**. Updating a package can skip updating Processes that use it; deployed Processes are never changed in place — an update only creates a new Process version (Task Management page).

## Versioning and changelog (official Tasks)

From `harmonization_rules.md`, the rules Frends applies to its own Tasks:
- `MAJOR.MINOR.PATCH`, and **PATCH is never changed**.
- A breaking change bumps **MAJOR**: renaming or removing an existing parameter is breaking; adding a parameter whose default keeps the current behaviour is not. When unsure, treat it as breaking.
- Everything else (fix, improvement, new optional parameter) bumps **MINOR**.
- `CHANGELOG.md` gets one entry per change at the top, written for the Task's user; a breaking line starts exactly with `- **[Breaking Change]** `.
- Task and test projects use the same target framework and the same analyzer versions; no `GlobalSuppressions.cs` (suppressions live in the shared `.editorconfig`); the build has no warnings.

## Debugging official Tasks

Sources: clone the repository the Task's docs page links (repository names do not follow package ids) → open the .sln → run unit tests first (some need a target system; check README) → replicate the issue as a unit test. Fix routes: (1) GitHub issue + contact Frends support, (2) fork + PR + email support, (3) copy source into your own Custom Task.

## Legacy template — maintenance only

`https://github.com/CommunityHiQ/TaskTemplate` (`dotnet new frendstask --name Frends.Community.X --className X --taskName Y --EnableCommunityTask true`) targets the older community-task style (`Frends.Community.*` prefix, MIT license). Treat it as **maintenance-only for existing community Tasks**; all new development should use the official template above. CommunityHiQ also hosts many older community Task repos.
