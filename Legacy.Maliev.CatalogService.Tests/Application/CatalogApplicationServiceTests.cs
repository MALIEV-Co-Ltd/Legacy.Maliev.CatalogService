using System.Text.Json;
using Legacy.Maliev.CatalogService.Application.Interfaces;
using Legacy.Maliev.CatalogService.Application.Models;
using Legacy.Maliev.CatalogService.Application.Services;
using Legacy.Maliev.CatalogService.Domain;
using Microsoft.Extensions.Time.Testing;
using Moq;

namespace Legacy.Maliev.CatalogService.Tests.Application;

public sealed class CatalogApplicationServiceTests
{
    [Fact]
    public async Task GetCountriesAsync_UnorderedRecords_ReturnsNameOrder()
    {
        var repository = new Mock<ICatalogRepository>();
        repository.Setup(value => value.ListAsync<Country>(It.IsAny<CancellationToken>()))
            .ReturnsAsync([new Country { Id = 2, Name = "Thailand" }, new Country { Id = 1, Name = "Japan" }]);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System);

        var countries = await service.GetCountriesAsync(CancellationToken.None);

        Assert.Equal(["Japan", "Thailand"], countries.Select(country => country.Name));
    }

    [Fact]
    public async Task GetCountriesAsync_StaleCache_ReturnsOwningRepositoryState()
    {
        var repository = new Mock<ICatalogRepository>(MockBehavior.Strict);
        repository.Setup(value => value.ListAsync<Country>(It.IsAny<CancellationToken>()))
            .ReturnsAsync([new Country { Id = 1, Name = "Japan" }]);
        var cache = new Mock<ICatalogCache>();
        cache.Setup(value => value.GetAsync<CountryResponse[]>("countries:all:v1", It.IsAny<CancellationToken>()))
            .ReturnsAsync([new CountryResponse(1, "Thailand", null, null, null, null, null, null)]);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System, cache.Object);

        var countries = await service.GetCountriesAsync(CancellationToken.None);

        Assert.Equal("Japan", Assert.Single(countries).Name);
        repository.Verify(value => value.ListAsync<Country>(It.IsAny<CancellationToken>()), Times.Once);
        repository.VerifyNoOtherCalls();
        cache.VerifyNoOtherCalls();
    }

    [Fact]
    public async Task CreateCountryAsync_ValidRequest_SetsUtcAuditTimestamps()
    {
        var repository = new Mock<ICatalogRepository>();
        Country? captured = null;
        repository.Setup(value => value.AddAsync(It.IsAny<Country>(), It.IsAny<CancellationToken>()))
            .Callback<Country, CancellationToken>((country, _) => captured = country)
            .Returns(Task.CompletedTask);
        var now = new DateTimeOffset(2026, 7, 15, 2, 0, 0, TimeSpan.Zero);
        var service = new CatalogApplicationService(repository.Object, new FakeTimeProvider(now));

        await service.CreateCountryAsync(new("Thailand", "Asia", "+66", "TH", "THA"), CancellationToken.None);

        Assert.NotNull(captured);
        Assert.Equal(now.UtcDateTime, captured.CreatedDate);
        Assert.Equal(now.UtcDateTime, captured.ModifiedDate);
    }

    [Fact]
    public async Task GetMaterialsAsync_SearchSortAndPage_PreservesLegacyBehavior()
    {
        var repository = new Mock<ICatalogRepository>();
        repository.Setup(value => value.ListMaterialsAsync(It.IsAny<CancellationToken>())).ReturnsAsync(
        [
            new Material { Id = 1, Name = "Aluminium 6061", MaterialNumber = "6061", MaterialGroup = new MaterialGroup { Name = "Aluminium" } },
            new Material { Id = 2, Name = "Steel 304", MaterialNumber = "304", MaterialGroup = new MaterialGroup { Name = "Steel" } },
            new Material { Id = 3, Name = "Steel 316", MaterialNumber = "316", MaterialGroup = new MaterialGroup { Name = "Steel" } },
        ]);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System);

        var page = await service.GetMaterialsAsync(MaterialSortType.MaterialNumber_Descending, "steel", 1, 1, CancellationToken.None);

        Assert.Equal(2, page.TotalRecords);
        Assert.Equal(2, page.TotalPages);
        Assert.True(page.HasNextPage);
        Assert.False(page.HasPreviousPage);
        Assert.Single(page.Items);
        Assert.Equal("316", page.Items[0].MaterialNumber);
    }

    [Theory]
    [InlineData(2, int.MaxValue - 1, 1)]
    [InlineData(2, int.MaxValue, 1)]
    [InlineData(1_073_741_825, 2, 2)]
    [InlineData(1_073_741_825, 4, 1)]
    [InlineData(1_431_655_767, 3, 1)]
    [InlineData(int.MaxValue, int.MaxValue, 1)]
    public async Task GetMaterialsAsync_DistantPage_PreservesFilteredTotalsWithoutRepeatingMaterials(
        int index, int size, int expectedTotalPages)
    {
        var repository = new Mock<ICatalogRepository>();
        repository.Setup(value => value.ListMaterialsAsync(It.IsAny<CancellationToken>())).ReturnsAsync(
        [
            new Material { Id = 1, Name = "Steel 1" },
            new Material { Id = 2, Name = "Steel 2" },
            new Material { Id = 3, Name = "Steel 3" },
            new Material { Id = 4, Name = "Copper" },
        ]);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System);

        var page = await service.GetMaterialsAsync(null, "steel", index, size, CancellationToken.None);

        Assert.Empty(page.Items);
        Assert.Equal(index, page.PageIndex);
        Assert.Equal(3, page.TotalRecords);
        Assert.Equal(expectedTotalPages, page.TotalPages);
        Assert.True(page.HasPreviousPage);
        Assert.False(page.HasNextPage);
    }

    [Fact]
    public async Task GetMaterialsAsync_CyclicEfGraph_UsesRepositoryProjectionRatherThanStaleCache()
    {
        var group = new MaterialGroup { Id = 7, Name = "Steel", Description = "Ferrous" };
        var material = new Material
        {
            Id = 3,
            Name = "Steel 316",
            MaterialNumber = "316",
            PricePerKilogram = 125.50m,
            CurrencyId = 138,
            MaterialGroupId = group.Id,
            MaterialGroup = group,
        };
        group.Materials.Add(material);

        var repository = new Mock<ICatalogRepository>();
        repository.Setup(value => value.ListMaterialsAsync(It.IsAny<CancellationToken>()))
            .ReturnsAsync([material]);
        var cache = new Mock<ICatalogCache>();
        cache.Setup(value => value.GetAsync<MaterialResponse[]>("materials:all:v1", It.IsAny<CancellationToken>()))
            .ReturnsAsync(JsonSerializer.Deserialize<MaterialResponse[]>("[{\"Id\":3,\"Name\":\"Stale steel\",\"PricePerKilogram\":1,\"CurrencyId\":17,\"MaterialGroup\":{\"Id\":7,\"Name\":\"Old group\"}}]")!);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System, cache.Object);

        var page = await service.GetMaterialsAsync(null, null, 1, 25, CancellationToken.None);

        var response = Assert.Single(page.Items);
        Assert.Equal(125.50m, response.PricePerKilogram);
        Assert.Equal(138, response.CurrencyId);
        Assert.Equal("Steel", response.MaterialGroup?.Name);
        Assert.Equal("Ferrous", response.MaterialGroup?.Description);
        Assert.Equal("Steel 316", response.Name);
        Assert.Equal("316", response.MaterialNumber);
        Assert.Contains("Steel", JsonSerializer.Serialize(response)); // Cyclic EF navigation is not leaked into the DTO.
        repository.Verify(value => value.ListMaterialsAsync(It.IsAny<CancellationToken>()), Times.Once);
        cache.Verify(value => value.GetAsync<MaterialResponse[]>("materials:all:v1", It.IsAny<CancellationToken>()), Times.Never);
        cache.Verify(value => value.SetAsync(
            "materials:all:v1",
            It.IsAny<MaterialResponse[]>(),
            It.IsAny<CancellationToken>()), Times.Never);
    }

    [Fact]
    public async Task UpdateMaterialGroupAsync_ExistingGroup_InvalidatesGroupAndEmbeddedMaterialCaches()
    {
        var repository = new Mock<ICatalogRepository>();
        repository.Setup(value => value.FindAsync<MaterialGroup>(7, It.IsAny<CancellationToken>()))
            .ReturnsAsync(new MaterialGroup { Id = 7, Name = "Old" });
        repository.Setup(value => value.UpdateAsync(It.IsAny<MaterialGroup>(), It.IsAny<CancellationToken>()))
            .Returns(Task.CompletedTask);
        var cache = new Mock<ICatalogCache>();
        cache.Setup(value => value.RemoveAsync(It.IsAny<string>(), It.IsAny<CancellationToken>())).Returns(Task.CompletedTask);
        var service = new CatalogApplicationService(repository.Object, TimeProvider.System, cache.Object);

        var updated = await service.UpdateMaterialGroupAsync(7, new("Steel", "Ferrous"), CancellationToken.None);

        Assert.True(updated);
        cache.Verify(value => value.RemoveAsync("material-groups:all:v1", It.IsAny<CancellationToken>()), Times.Once);
        cache.Verify(value => value.RemoveAsync("materials:all:v1", It.IsAny<CancellationToken>()), Times.Once);
    }
}
