#!/usr/bin/env -S dotnet run --file
#:property PublishAot=false
#:property TreatWarningsAsErrors=true
#:include ../Legacy.Maliev.CatalogService.Tests/Integration/FixtureCleanup.cs

// dotnet run --file tools/verify-fixture-cleanup.cs
// Synthetic delegates only. Keep the existing native execution roster unchanged.
using System.Collections.Concurrent;
using Legacy.Maliev.CatalogService.Tests.Integration;

var trace = new List<string>();
var first = new InvalidOperationException();
var cancelled = new OperationCanceledException();

await Check(null, null);
await Check(first, null);
await Check(null, cancelled);
await Check(first, cancelled);
CheckHandoff(null, null);
CheckHandoff(first, null);
CheckHandoff(cancelled, null);
CheckHandoff(first, cancelled);
var lifetimeChecks = Task.WhenAll(
    CheckBeforeStart(),
    CheckImmediate(null, null),
    CheckImmediate(first, null),
    CheckImmediate(cancelled, null),
    CheckImmediate(first, cancelled),
    CheckPending(null, null),
    CheckPending(null, new OperationCanceledException()),
    CheckPending(new ApplicationException(), null),
    CheckPending(new OperationCanceledException(), new ApplicationException()));
try
{
    await lifetimeChecks.WaitAsync(TimeSpan.FromSeconds(15));
}
catch
{
    if (lifetimeChecks.Exception is null) throw;
    foreach (var failure in lifetimeChecks.Exception.InnerExceptions)
        Console.Error.WriteLine(failure);
    return 1;
}

Console.WriteLine("Four release, four handoff and nine fixture lifetime scenarios passed.");
return 0;

async Task Check(Exception? syncError, Exception? asyncError)
{
    trace.Clear();
    Exception? observed = null;
    try
    {
        await FixtureCleanup.DisposeAsync(
            null,
            FixtureCleanup.Sync(new SynchronousProbe(() => Release("key", syncError))),
            new AsyncProbe(() => Release("cache", asyncError)),
            new AsyncProbe(() => Release("database", null)));
    }
    catch (Exception error)
    {
        observed = error;
    }

    if (!trace.SequenceEqual(["key", "cache", "database"]))
        throw new InvalidOperationException("Every release must finish once in order.");

    if (syncError is not null && asyncError is not null)
    {
        if (observed is not AggregateException failures ||
            !failures.InnerExceptions.SequenceEqual([syncError, asyncError]))
            throw new InvalidOperationException("Expected both cleanup failures in release order.");
    }
    else if (!ReferenceEquals(observed, syncError ?? asyncError))
    {
        throw new InvalidOperationException("Expected the original cleanup result.");
    }
}

void Release(string name, Exception? error)
{
    trace.Add(name);
    if (error is not null) throw error;
}

static void Require(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
}

static void CheckHandoff(Exception? validationError, Exception? cleanupError)
{
    int releases = 0;
    var resource = new SynchronousProbe(() =>
    {
        releases++;
        if (cleanupError is not null) throw cleanupError;
    });
    Exception? observed = null;
    try
    {
        using var returned = FixtureCleanup.Validate(resource, _ =>
        {
            if (validationError is not null) throw validationError;
        });
        Require(ReferenceEquals(returned, resource) && releases == 0, "Return the live resource to its caller.");
    }
    catch (Exception error)
    {
        observed = error;
    }

    Require(releases == 1, "Exactly one owner must release the resource.");
    if (validationError is not null && cleanupError is not null)
        Require(observed is AggregateException both && both.InnerExceptions.SequenceEqual([validationError, cleanupError]),
            "Keep validation and cleanup failures in order.");
    else
        Require(ReferenceEquals(observed, validationError), "Preserve the original validation outcome.");
}

static async Task<Exception?> Observe(Task task)
{
    try
    {
        await task.WaitAsync(TimeSpan.FromSeconds(5));
        return null;
    }
    catch (Exception error)
    {
        return error;
    }
}

static void CheckStartResult(Task task, Exception? observed, Exception? setupError, Exception? releaseError)
{
    if (setupError is not null && releaseError is not null)
    {
        Require(task.IsFaulted && observed is AggregateException both &&
            both.InnerExceptions.SequenceEqual([setupError, releaseError]), "Keep setup and release errors in order.");
        return;
    }

    Require(ReferenceEquals(observed, setupError) && task.IsCanceled == (setupError is OperationCanceledException),
        "Preserve the original startup outcome.");
}

static async Task CheckBeforeStart()
{
    var calls = new List<string>();
    var lifetime = new FixtureLifetime(
        () => { calls.Add("start"); return Task.CompletedTask; },
        () => { calls.Add("release"); return Task.CompletedTask; });

    await lifetime.DisposeAsync();
    await lifetime.DisposeAsync();
    Require(await Observe(lifetime.InitializeAsync()) is InvalidOperationException &&
        calls.SequenceEqual(["release"]), "A disposed fixture cannot start or release twice.");
}

static async Task CheckImmediate(Exception? setupError, Exception? releaseError)
{
    var calls = new List<string>();
    var lifetime = new FixtureLifetime(
        () => { calls.Add("start"); return setupError is null ? Task.CompletedTask : throw setupError; },
        () => { calls.Add("release"); return releaseError is null ? Task.CompletedTask : throw releaseError; });

    var started = lifetime.InitializeAsync();
    CheckStartResult(started, await Observe(started), setupError, releaseError);
    Require(calls.SequenceEqual(setupError is null ? ["start"] : ["start", "release"]),
        "Failed setup must clean up before returning. Successful setup must stay live.");
    Require(await Observe(lifetime.InitializeAsync()) is InvalidOperationException, "Startup may only run once.");
    var cleanup = lifetime.DisposeAsync();
    Require(ReferenceEquals(await Observe(cleanup), releaseError) && cleanup.IsCanceled == (releaseError is OperationCanceledException)
        && calls.SequenceEqual(["start", "release"]), "Disposal must reuse the original cleanup result.");
}

static async Task CheckPending(Exception? setupError, Exception? releaseError)
{
    var calls = new ConcurrentQueue<string>();
    var start = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    var requested = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    var releasing = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    var finish = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
    var lifetime = new FixtureLifetime(async () =>
    {
        calls.Enqueue("start");
        await start.Task;
        calls.Enqueue("settled");
        if (setupError is not null) throw setupError;
    }, async () =>
    {
        calls.Enqueue("release");
        releasing.SetResult();
        await finish.Task;
        calls.Enqueue("done");
        if (releaseError is not null) throw releaseError;
    });

    var started = lifetime.InitializeAsync();
    var requests = Enumerable.Range(0, 4).Select(async _ =>
    {
        await requested.Task;
        return lifetime.DisposeAsync();
    }).ToArray();
    requested.SetResult();
    var pending = await Task.WhenAll(requests).WaitAsync(TimeSpan.FromSeconds(5));
    Require(!started.IsCompleted && pending.All(task => !task.IsCompleted && ReferenceEquals(task, pending[0]))
        && calls.SequenceEqual(["start"]), "Concurrent disposal must wait for setup.");

    start.SetResult();
    await releasing.Task.WaitAsync(TimeSpan.FromSeconds(5));
    Require(!pending[0].IsCompleted && ReferenceEquals(pending[0], lifetime.DisposeAsync())
        && (setupError is null || !started.IsCompleted), "Do not abandon a pending release.");
    Require(await Observe(lifetime.InitializeAsync()) is InvalidOperationException, "A second startup must be rejected.");
    finish.SetResult();
    CheckStartResult(started, await Observe(started), setupError, releaseError);
    Require(ReferenceEquals(await Observe(pending[0]), releaseError) && ReferenceEquals(lifetime.DisposeAsync(), pending[0])
        && pending[0].IsCanceled == (releaseError is OperationCanceledException)
        && calls.SequenceEqual(["start", "settled", "release", "done"]), "All callers must share one ordered release.");
}

sealed class SynchronousProbe(Action release) : IDisposable
{
    public void Dispose() => release();
}

sealed class AsyncProbe(Action release) : IAsyncDisposable
{
    public async ValueTask DisposeAsync()
    {
        await Task.Yield();
        release();
    }
}
