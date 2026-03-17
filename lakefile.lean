import Lake
open Lake DSL

package leanbot where
  leanOptions := #[
    ⟨`autoImplicit, false⟩
  ]

@[default_target]
lean_lib Leanbot where
  srcDir := "."
