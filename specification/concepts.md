# Concepts

**A request crosses two attested workloads.** A client connects to the gateway, which runs in a confidential
VM. The gateway forwards to a model workload, which runs in another. Each is a dstack CVM on Intel TDX; model
workloads that need GPUs also use NVIDIA confidential GPUs.

**The client checks the first hop; the gateway checks the second.** The client verifies the gateway's TDX quote
and binds its connection to it. Before forwarding, the gateway's measured code verifies the model workload's
quote and binds that connection too. Trust in the second hop therefore follows from the gateway's code, not
from a check the client ran. Model workloads require a credential on every path, including the one that serves
their attestation, so an outside party cannot ask a model workload for a quote. The gateway publishes what it
verified at `/v1/aci/sessions`, including each workload's quote, which anyone can verify again.

**A quote identifies a compose, not a promise.** dstack measures one document per CVM, the app-compose: the
Docker Compose file plus a few settings. Its SHA-256 is the *compose hash*, and it is in the quote. Everything
a CVM runs is named in that document: images by digest, model weights by revision and, where the release lists
them, by a manifest of each file's SHA-256.

**The unit of trust is a release.** A compose hash means something only if you can find the source that
produces it. A release of [confidential-models](https://github.com/Phala-Network/confidential-models) is a tag
whose source renders, byte for byte, to the app-compose of each CVM of one workload. The release's files are
signed by the workflow that produced them, at that tag.

**A signature says "published", not "current".** A release stays signed forever. Which releases stand now is a
separate, signed list, `accepted-releases.json`. Removing a release from it revokes it.

**A workload is not a model.** One compose template is a *workload*. It can serve several models and run as
several dstack apps, each named by its KMS and app ID. Each app has its own compose hash because its domain and KMS
are part of the document, and release files are named by app ID (`app-compose.<app_id>.json`).

**A digest pins an image; it does not explain it.** Pinning by digest fixes which image runs. What the image
was built from is a separate question, answered only where the builder publishes a signed build attestation.
Each release records, per image, whether one was verified.
