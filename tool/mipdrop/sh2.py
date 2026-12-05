from __future__ import annotations

from functools import partial

from . import shf, zen51

make_plan = partial(shf.make_plan, fmt=zen51)
verify = partial(shf.verify, fmt=zen51)
write = shf.write
drop_count = shf.drop_count
texture_chunks = shf.texture_chunks
ucas_of = shf.ucas_of
find_utocs = shf.find_utocs
