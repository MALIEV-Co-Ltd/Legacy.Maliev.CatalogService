using System.Net;
using System.Text.Json;

namespace Legacy.Maliev.CatalogService.Tests.Integration;

public sealed class MaterialPageOffsetHttpTests(MaterialCollectionFailureFixture fixture) : IClassFixture<MaterialCollectionFailureFixture>, IAsyncLifetime
{
    public Task InitializeAsync() => fixture.ResetAsync();
    public Task DisposeAsync() => Task.CompletedTask;

    [Theory]
    [InlineData("index=1073741825")]
    [InlineData("index=1073741825&size=2")]
    [InlineData("index=1073741825&size=4")]
    [InlineData("index=6700418&size=641")]
    public async Task PastEndPage_LargeOffsetReturnsNotFoundWithoutRepeatingMaterials(string query)
    {
        var before = await fixture.SnapshotAsync();
        using var host = fixture.Start();
        using var client = fixture.Client(host, "read-only");
        const string route = "/materials?sort=MaterialId_Ascending&";

        using var last = await client.GetAsync(route + "index=2&size=1");
        Assert.Equal(HttpStatusCode.OK, last.StatusCode);
        using var page = JsonDocument.Parse(await last.Content.ReadAsStringAsync());
        Assert.Equal(2, page.RootElement.GetProperty("TotalRecords").GetInt32());
        var material = Assert.Single(page.RootElement.GetProperty("Items").EnumerateArray());
        Assert.Equal(2, material.GetProperty("Id").GetInt32());

        using var response = await client.GetAsync(route + query);
        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
        Assert.Equal(before, await fixture.SnapshotAsync());
    }
}
