#!/usr/bin/env python3
"""RV-IOTC v0.1: which fence after a set of configuration changes (spec section 8).

IOFENCE_SD(S) completes when every configuration write issued before it is observed by the
checker and every request classified under an SDID of S and authorized before it has
completed. The plan returned is the smallest that is safe under that definition:
  * MPT change of SD s (followed by MPTINVAL for s)          -> IOFENCE_SD({s})
  * device moved by an SDCL change from old SDIDs to new ones -> IOFENCE_SD(old SDIDs)
    (fencing the new owner is not enough: tla/IOFENCE_SD.tla, case sdcl/target)
  * page withdrawn from several SDIDs                         -> IOFENCE_SD(all of them)
  * mode change, root PPN change, or old SDIDs unknown        -> global IOFENCE
A local fence never replaces a global one: any change whose set of SDIDs is unknown or
covers every SDID gives a global fence. Paths that bypass the checker keep their own
fences: IOMMU invalidation + IOFENCE.C, MFENCE.PA for the harts.
"""
def fence_plan(changes):
    sd, glob, extra = set(), False, []
    for c in changes:
        k = c["kind"]
        if k in ("mode", "root_ppn", "sdcfg_global"):
            glob = True
        elif k == "mpt" or k == "page_shared":
            sd |= set(c["sdids"])
        elif k == "sdcl_move":
            if c.get("old") is None:
                glob = True
            else:
                sd |= set(c["old"])
        else:
            glob = True                          # unknown change: global
        if c.get("iommu"): extra.append("IOMMU_INVAL+IOFENCE.C")
        if c.get("harts"): extra.append("MFENCE.PA")
    if glob:
        return {"fence": "global", "sdids": None, "extra": extra}
    return {"fence": "local", "sdids": sd, "extra": extra}
