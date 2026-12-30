# Material pages beyond the result set

Catalog [#155](https://github.com/MALIEV-Co-Ltd/Legacy.Maliev.CatalogService/issues/155) corrects a repeated-page result in the signed `GET /materials` list.

After filtering and sorting, the service numbers pages from one. It calculates the offset in a 64-bit integer before checking the length of the filtered array. Even the largest bindable index and size give an offset below 2⁶². Only offsets strictly inside the array are converted to a 32-bit skip count. A distant page therefore has no items and the controller returns its existing 404. The service preserves the requested page, filtered count and page flags.

| Index | Size | With two matching materials | Previous 32-bit offset |
| ---: | ---: | --- | ---: |
| 2 | 1 | Second material, 200 | 1 |
| 1073741825 | omitted | 404 | −2147483648 |
| 1073741825 | 2 | 404 | −2147483648 |
| 1073741825 | 4 | 404 | 0 |
| 6700418 | 641 | 404 | 1 |

The change preserves index clamping, [explicit zero and omitted size](material-zero-size-source-parity-20261010.md), ordinary filtering, permissions and negative-size handling. The earlier shared pagination helper also uses 32-bit multiplication. This is a deliberate correction in Catalog. The provider behavior tracked by #27 remains unqualified.

## Reproduce with isolated fixtures

Run the existing synthetic CI workflow on a reviewed source PR. The full run requires the 4,757 previous native identities plus six application and four signed HTTP cases. Each HTTP case first reads the last valid row, then requests an exhausted page and compares the stored fixture before and after. Run just these cases in the same isolated test environment with a built solution.

```sh
dotnet test Legacy.Maliev.CatalogService.slnx --no-build --filter 'FullyQualifiedName~GetMaterialsAsync_DistantPage|FullyQualifiedName~MaterialPageOffsetHttpTests'
```

For an offline check of the roster reader, place the original unmodified [#154 main validation archive](https://github.com/MALIEV-Co-Ltd/Legacy.Maliev.CatalogService/actions/runs/52677578513/artifacts/18210024301) in a private directory as `18210024301.zip`. Run `python3 -IB scripts/test-catalog-page-roster.py <directory>` with Python 3.11 or later. The reader verifies the archive digest. A retained historical report must match its own source revision. Discovery and earlier runs cannot pass the current full validation gate.

Keep the existing coverage gate, all 48 diagnostic exports and the focused health and material runs. This change requires no database migration. The previous source revision is `55adc748b92a08d6a8cc1837eebded6f564720a4`.
