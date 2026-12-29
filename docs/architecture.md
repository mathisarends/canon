# Architecture

The package depends on Dishka and Pydantic. Each optional adapter owns its dependencies.
Smelt checks the dependency graph in [smelt.yml](../smelt.yml).

- `canon.model`, `canon.access`, `canon.errors`, `canon.declarations` and `canon.injection`
  describe the application without evaluating settings or opening resources.
- `canon` exports the public composition API. Feature methods stay ordinary Python functions.
- A feature or worker declares a dependency with `service = inject(Service)`. An annotated
  parameter uses `service: Service = inject()`. The same reference can supply a setting to
  a decorator during class definition.
