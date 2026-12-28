using System.Diagnostics.Metrics;
using System.Globalization;
using System.Net;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using OpenTelemetry.Metrics;

namespace Legacy.Maliev.CatalogService.Tests.Integration;

[Collection("Read-only catalog process environment")]
public sealed class CatalogMetricsHttpTests
{
    [Fact]
    public async Task CatalogMetrics_ServesNumericSamplesWithoutDatabaseWork()
    {
        using var environment = new CatalogEnvironmentScope(null);
        using var fixture = new CatalogDocumentationHost("Production");
        var prefix = $"catalog_probe_{Guid.NewGuid():N}";
        using var meter = new Meter(prefix);
        await using var host = fixture.Host.WithWebHostBuilder(builder =>
            builder.ConfigureTestServices(services =>
                services.ConfigureOpenTelemetryMeterProvider(metrics => metrics.AddMeter(meter.Name))));
        using var client = host.CreateClient(new WebApplicationFactoryClientOptions { AllowAutoRedirect = false });

        meter.CreateCounter<long>($"{prefix}_requests").Add(3);
        meter.CreateGauge<double>($"{prefix}_ratio").Record(0.75);
        meter.CreateHistogram<double>($"{prefix}_duration").Record(1.25);

        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        client.DefaultRequestHeaders.Accept.ParseAdd("text/plain; version=0.0.4");
        using var response = await client.GetAsync("/catalog/metrics", deadline.Token);
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var body = await response.Content.ReadAsStringAsync(deadline.Token);
        fixture.AssertNoDatabaseWork();
        Assert.NotEmpty(body);
        Assert.Equal("text/plain", response.Content.Headers.ContentType?.MediaType);
        var lines = body.Split('\n', StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries);
        AssertSample($"{prefix}_requests_total", 3);
        AssertSample($"{prefix}_ratio", 0.75);
        AssertSample($"{prefix}_duration_count", 1);
        AssertSample($"{prefix}_duration_sum", 1.25);

        void AssertSample(string name, double expected)
        {
            var line = Assert.Single(lines, row => row.StartsWith(name + " ", StringComparison.Ordinal)
                || row.StartsWith(name + "{", StringComparison.Ordinal));
            // Scope labels precede the numeric sample. A timestamp may follow it.
            int offset = line[name.Length] == '{' ? line.IndexOf('}') + 1 : name.Length;
            string sample = line[offset..].TrimStart().Split(' ', 2)[0];
            Assert.Equal(expected, double.Parse(sample, CultureInfo.InvariantCulture));
        }
    }
}
