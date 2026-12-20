using Legacy.Maliev.CatalogService.Data;
using Legacy.Maliev.CatalogService.Domain;
using Microsoft.EntityFrameworkCore;
using Npgsql;

// Disposable fixture tool only. Never install this assembly in the Catalog API image.
if (args.Length != 1 || args[0] is not ("healthy" or "drift"))
    throw new InvalidOperationException("Specify one disposable case");
var raw = Environment.GetEnvironmentVariable("CATALOG_SMOKE_ADMIN_CONNECTION");
if (string.IsNullOrEmpty(raw))
    throw new InvalidOperationException("Disposable connection missing");
var cs = new NpgsqlConnectionStringBuilder(raw);
if (!string.Equals(cs.Host, "catalog-db", StringComparison.Ordinal)
    || !string.Equals(cs.Database, "catalog_smoke", StringComparison.Ordinal)
    || !string.Equals(cs.Username, "catalog_smoke_admin", StringComparison.Ordinal)
    || cs.Port != 5432 || cs.Pooling)
    throw new InvalidOperationException("Wrong disposable fixture destination");
await using var context = new CatalogDbContext(new DbContextOptionsBuilder<CatalogDbContext>().UseNpgsql(cs.ConnectionString).Options);
if (args[0] == "drift")
{
    if (!(await context.Database.GetAppliedMigrationsAsync()).Any())
        throw new InvalidOperationException("Restore the prepared catalog before applying drift");
    var materialId = await context.Materials.Where(row => row.Name == "PLA").Select(row => row.Id).SingleAsync();
    var colorId = await context.Colors.Where(row => row.Name == "White").Select(row => row.Id).SingleAsync();
    var control = await context.MaterialHasColors.SingleAsync(row =>
        row.MaterialId == materialId && row.ColorId == colorId);
    context.MaterialHasColors.Remove(control);
    if (await context.SaveChangesAsync() != 1)
        throw new InvalidOperationException("Expected exactly one negative-control mutation");
    Console.WriteLine("Applied exactly one disposable Catalog drift row");
    return;
}
if (await context.Database.GetAppliedMigrationsAsync() is { } existing && existing.Any())
    throw new InvalidOperationException("Fresh disposable fixture required");
await context.Database.MigrateAsync();
await context.Database.ExecuteSqlRawAsync("TRUNCATE TABLE \"Material\", \"MaterialGroup\", \"Color\", \"SurfaceFinish\", \"MaterialHasColor\", \"MaterialHasSupplier\", \"MaterialHasSurfaceFinish\" RESTART IDENTITY CASCADE");
var plastics = new MaterialGroup { Name = "Plastics" };
var other = new MaterialGroup { Name = "Other" };
var finish = new SurfaceFinish { Name = "As printed" };
// Independent source literals; no expected catalog is constructed by the reconciler under test.
(string Name, decimal? Density, string Colors)[] definitions =
[
    ("PLA", 1350m, "Random color|Black|White|Gray|Silver|Red|Orange|Yellow|Green|Blue|Purple|Pink|Other"),
    ("PETG", 1270m, "Random color|Black|White|Gray|Transparent|Red|Orange|Yellow|Green|Blue"),
    ("HIPS", 1040m, "White"), ("ABS", 1040m, "Random color|Black|White|Gray|Red|Yellow|Green|Blue"),
    ("ASA", 1070m, "Random color|Black|White|Gray|Raw"), ("TPU (Shore 95A)", 1210m, "Black|White"),
    ("Polycarbonate (PC)", 1200m, "Black|Transparent"), ("PA6", 1140m, "Raw|Black"),
    ("PA12", 1010m, "Raw|Black"), ("PLA-CF", 1290m, "Black"), ("PETG-CF", 1290m, "Black"),
    ("PET-CF", 1300m, "Black"), ("PA-CF", 1160m, "Black"), ("ASA-CF", 1110m, "Black"),
    ("PETG-ESD", 1310m, "Black"), ("PA612-ESD", 1100m, "Black"), ("ABS-ESD", 970m, "Black"),
    ("ABS-FR", 1150m, "Black"), ("PC-FR", 1250m, "Black"), ("Resin Standard", null, "Gray|Black|White"),
    ("Resin Tough", null, "Gray|Black"), ("Resin Clear", null, "Transparent"),
    ("Elastic Resin", null, "Black|Transparent"), ("Castable Wax Resin", null, "Green"), ("PVA", 1230m, "Raw"),
];
var colors = definitions.SelectMany(row => row.Colors.Split('|')).Distinct(StringComparer.Ordinal)
    .ToDictionary(name => name, name => new Color { Name = name }, StringComparer.Ordinal);
context.AddRange(plastics, other, finish);
context.AddRange(colors.Values);
var materials = definitions.ToDictionary(row => row.Name, row => new Material
{
    Name = row.Name,
    MaterialGroup = plastics,
    Printable = true,
    DensityKilogramPerCubicMeter = row.Density,
    CreatedDate = new(2020, 1, 2),
    ModifiedDate = new(2020, 1, 3),
});
materials["PLA"].Machinable = true;
materials["PLA"].PricePerKilogram = 456m;
materials["PLA"].CurrencyId = 17;
materials["PLA"].Comment = "Synthetic private fixture sentinel";
var historical = new Material { Name = "PC-ESD", MaterialGroup = other, Printable = true, DensityKilogramPerCubicMeter = 1200m };
context.AddRange(materials.Values);
context.Add(historical);
await context.SaveChangesAsync();
foreach (var row in definitions)
{
    foreach (string color in row.Colors.Split('|'))
        context.MaterialHasColors.Add(new MaterialHasColor { MaterialId = materials[row.Name].Id, ColorId = colors[color].Id });
    context.MaterialHasSurfaceFinishes.Add(new MaterialHasSurfaceFinish { MaterialId = materials[row.Name].Id, SurfaceFinishId = finish.Id });
}
context.MaterialHasSuppliers.Add(new MaterialHasSupplier { MaterialId = historical.Id, SupplierId = 73 });
await context.SaveChangesAsync();
Console.WriteLine("Disposable Catalog fixture prepared: " + args[0]);
