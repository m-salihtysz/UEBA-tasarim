"""Dense (user, day, hour, feature) tensors from the `hourly` table; shared by Faz 2 and Faz 3 drivers."""
import numpy as np
import pyarrow as pa


def load_tensor(con, users: list[str], d0, ndays: int, prefix: str, cols: list[str]) -> np.ndarray:
    """(U, ndays*24, len(cols)) float32, NaN where the user has no grid row yet."""
    U = len(users)
    con.register("umap_src", pa.table({"u": users, "ui": np.arange(U, dtype=np.int32)}))
    arr = np.full((U, ndays * 24, len(cols)), np.nan, dtype=np.float32)
    sel = ", ".join(f"{prefix}_{c}" for c in cols)
    data = con.execute(
        f"SELECT m.ui AS ui, CAST(date_diff('hour', TIMESTAMP '{d0} 00:00:00', h.h) AS INTEGER) AS t, {sel} "
        f"FROM hourly h JOIN umap_src m ON m.u = h.u").fetchnumpy()
    for k, c in enumerate(cols):
        arr[data["ui"], data["t"], k] = data[f"{prefix}_{c}"]
    con.unregister("umap_src")
    return arr
