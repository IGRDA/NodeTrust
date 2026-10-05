# contracts-codegen

Generates Pydantic v2 models and TypeScript types from contracts/schema. Owns generation and nothing else.

## Owns
- JSON Schema -> Pydantic v2
- JSON Schema -> TypeScript
- A CI check that fails if generated code has drifted from the schema

## Does not own
- Containing any domain logic.
- Being bypassed by hand-written types that duplicate a schema.
