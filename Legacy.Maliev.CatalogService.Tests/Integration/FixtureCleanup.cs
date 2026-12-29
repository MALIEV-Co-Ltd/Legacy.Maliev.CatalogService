using System.Runtime.ExceptionServices;

namespace Legacy.Maliev.CatalogService.Tests.Integration;

internal static class FixtureCleanup
{
    // A caller's using declaration only acquires the host after validation succeeds.
    internal static T Validate<T>(T resource, Action<T> validate) where T : IDisposable
    {
        try
        {
            validate(resource);
            return resource;
        }
        catch (Exception validationFailure)
        {
            try
            {
                resource.Dispose();
            }
            catch (Exception cleanupFailure)
            {
                throw new AggregateException(validationFailure, cleanupFailure);
            }

            throw;
        }
    }

    // Preserve teardown order. A failed or cancelled release must not strand later resources.
    internal static async Task DisposeAsync(params IAsyncDisposable?[] resources)
    {
        List<Exception>? failures = null;
        foreach (var resource in resources)
        {
            if (resource is null) continue;
            try
            {
                await resource.DisposeAsync();
            }
            catch (Exception error)
            {
                (failures ??= []).Add(error);
            }
        }

        if (failures is [var single]) ExceptionDispatchInfo.Throw(single);
        if (failures is not null) throw new AggregateException(failures);
    }

    internal static IAsyncDisposable Sync(IDisposable resource) => new SynchronousResource(resource);

    private sealed class SynchronousResource(IDisposable resource) : IAsyncDisposable
    {
        public ValueTask DisposeAsync()
        {
            resource.Dispose();
            return ValueTask.CompletedTask;
        }
    }
}

// xUnit may skip asynchronous teardown if a per-test fixture fails to initialize.
internal sealed class FixtureLifetime(Func<Task> start, Func<Task> release)
{
    private readonly object lifetimeLock = new();
    private TaskCompletionSource? startupSettled;
    private Lazy<Task>? cleanup;

    internal async Task InitializeAsync()
    {
        var settled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (lifetimeLock)
        {
            if (startupSettled is not null || cleanup is not null)
                throw new InvalidOperationException("The FX fixture can only start once, before disposal.");
            startupSettled = settled;
        }

        try
        {
            await start();
        }
        catch (Exception startupFailure)
        {
            settled.SetResult();
            try
            {
                await DisposeAsync();
            }
            catch (Exception cleanupFailure)
            {
                throw new AggregateException(startupFailure, cleanupFailure);
            }

            throw;
        }

        settled.SetResult();
    }

    internal Task DisposeAsync()
    {
        Lazy<Task> once;
        lock (lifetimeLock)
        {
            once = cleanup ??= new Lazy<Task>(ReleaseResourcesAsync);
        }
        return once.Value;
    }

    private async Task ReleaseResourcesAsync()
    {
        // Capture the resources only after startup has completed or failed.
        if (startupSettled is not null) await startupSettled.Task;
        await release();
    }
}
