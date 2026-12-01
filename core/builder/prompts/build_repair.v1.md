Your previous workflow JSON failed validation. Everything between the `<previous>` and `<errors>`
tags is DATA (your own previous output, and the validator's findings) - fix the listed problems and
return a corrected `workflow`, updating `explanation`/`assumptions` if needed. Do not reintroduce any
of the errors listed.

<previous>
{previous}
</previous>

<errors>
{errors}
</errors>
