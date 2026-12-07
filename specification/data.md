# Data

What is protected when a request is served, what Phala as the operator can still see, and what this
specification does not protect.

## Protected

For a request that enters on a TEE-only hostname:

| Data | Where it exists in plaintext |
| --- | --- |
| Prompt, messages, tool definitions and results, attachments | The client, the gateway CVM, and the model workload's CVM that serves the request |
| Response, including reasoning and tool calls | The same three places |

Nothing else receives them. The gateway does not log or report request or response bodies, and it reads an
upstream error body only to classify it. The gateway's own documentation lists every field that leaves the
request path and the code that defines it:
[Who receives what](https://github.com/Dstack-TEE/private-ai-gateway/blob/main/docs/attested-confidential-inference.md#who-receives-what).

## Visible to the operator

Confidential computing protects memory, not metadata. Phala, as operator of the service and the hosts, can see:

- network metadata: client address, timing, request and response sizes;
- per request, through the control plane, which is not confidential: a hash of the API key, the requested
  model, the endpoint, the caller's routing options, token counts and other usage figures, status and timings,
  and a keyed hash used to route repeated conversations to the same cache. The key of that hash stays inside
  the gateway CVM;
- account records.

## Not protected by this model

- Anything the client's own software does with the prompt or the response.
- What a model workload writes to its logs. The log destinations are in its measured compose; this model makes
  no claim about log content yet.
- Requests that enter on a hostname that is not TEE-only, and requests served by third parties. See
  [boundary.md](contracts/boundary.md).
