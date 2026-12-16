//! Accepting a plan: check it, order its steps by their prerequisites with
//! petgraph's topological sort, and digest its canonical form.

use std::collections::BTreeMap;

use crate::messages::{GOAL_LIMIT, Plan, PlanAccepted, Problem, ProblemKind, digest};
use petgraph::algo::{tarjan_scc, toposort};
use petgraph::graph::DiGraph;

/// Accepts a plan, or returns every problem found, each naming its steps.
pub fn accept(plan: &Plan) -> Result<PlanAccepted, Vec<Problem>> {
    use ProblemKind::*;

    if plan.message != Plan::MARKER {
        let detail = format!(
            "expected a {} message, found {:?}",
            Plan::MARKER,
            plan.message
        );
        return Err(vec![Problem::new(Unreadable, &[], detail)]);
    }
    if plan.steps.is_empty() {
        return Err(vec![Problem::new(
            NoSteps,
            &[],
            "the plan has no steps".into(),
        )]);
    }

    let canonical = canonical(plan);

    let mut problems = Vec::new();
    if plan
        .goal
        .as_ref()
        .is_some_and(|goal| goal.len() > GOAL_LIMIT)
    {
        let detail = format!("the goal is longer than {GOAL_LIMIT} bytes");
        problems.push(Problem::new(TooLong, &[], detail));
    }
    let mut graph = DiGraph::<&str, ()>::new();
    let mut nodes = BTreeMap::new();
    for step in &canonical.steps {
        let id = step.id.as_str();
        let names = [&step.id]
            .into_iter()
            .chain(&step.prerequisites)
            .chain(&step.checks);
        for name in names.filter(|name| !is_name(name)) {
            let detail = format!("step {id:?}: {name:?} is not a valid step or check name");
            problems.push(Problem::new(InvalidName, &[id], detail));
        }
        if nodes.insert(id, graph.add_node(id)).is_some() {
            problems.push(Problem::new(
                DuplicateStep,
                &[id],
                format!("two steps are {id:?}"),
            ));
        }
        if step.checks.is_empty() {
            let detail = format!("step {id:?} names no check, so it can never be verified");
            problems.push(Problem::new(NoChecks, &[id], detail));
        }
    }
    for step in &canonical.steps {
        let id = step.id.as_str();
        for prerequisite in &step.prerequisites {
            match nodes.get(prerequisite.as_str()) {
                Some(&before) => {
                    graph.add_edge(before, nodes[id], ());
                }
                None => {
                    let detail = format!("step {id:?} needs {prerequisite:?}, which is no step");
                    problems.push(Problem::new(UnknownPrerequisite, &[id], detail));
                }
            }
        }
    }
    if !problems.is_empty() {
        return Err(problems);
    }

    let order = match toposort(&graph, None) {
        Ok(order) => order
            .into_iter()
            .map(|node| graph[node].to_owned())
            .collect(),
        Err(_) => {
            let cycles = tarjan_scc(&graph).into_iter().filter(|component| {
                component.len() > 1 || graph.contains_edge(component[0], component[0])
            });
            let problems = cycles.map(|component| {
                let steps: Vec<&str> = component.iter().map(|&node| graph[node]).collect();
                let problem = Problem::new(Cycle, &steps, String::new());
                let detail = match problem.steps.as_slice() {
                    [step] => format!("step {step:?} is its own prerequisite"),
                    steps => format!("steps {} form a cycle of prerequisites", steps.join(", ")),
                };
                Problem { detail, ..problem }
            });
            return Err(problems.collect());
        }
    };

    let bytes = serde_json::to_vec(&canonical).expect("a plan always serializes");
    Ok(PlanAccepted::new(digest(&bytes), order))
}

/// The plan's canonical form: steps by ID and prerequisites sorted, so the
/// order of either in the file changes neither the step order nor the digest.
pub fn canonical(plan: &Plan) -> Plan {
    let mut canonical = plan.clone();
    canonical.steps.sort_by(|a, b| a.id.cmp(&b.id));
    for step in &mut canonical.steps {
        step.prerequisites.sort();
    }
    canonical
}

/// Whether name matches `messages::NAME_PATTERN`.
fn is_name(name: &str) -> bool {
    !name.is_empty()
        && name.split('-').all(|word| {
            !word.is_empty()
                && word
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        })
}

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};

    use super::{accept, is_name};
    use crate::messages::{Plan, ProblemKind};

    fn plan(steps: Value) -> Plan {
        serde_json::from_value(json!({"message": "plan/v1", "steps": steps})).unwrap()
    }

    fn step(id: &str, prerequisites: &[&str]) -> Value {
        json!({"id": id, "prerequisites": prerequisites, "checks": [id]})
    }

    fn refusal(plan: &Plan) -> Vec<(ProblemKind, Vec<String>)> {
        let problems = accept(plan).err().expect("the plan was accepted");
        problems
            .into_iter()
            .map(|problem| (problem.kind, problem.steps))
            .collect()
    }

    fn names(names: &[&str]) -> Vec<String> {
        names.iter().map(|&name| name.to_owned()).collect()
    }

    #[test]
    fn orders_each_step_after_its_prerequisites() {
        let accepted = accept(&plan(json!([
            step("show", &["return"]),
            step("return", &["store"]),
            step("store", &[]),
        ])))
        .unwrap();

        assert_eq!(accepted.order, names(&["store", "return", "show"]));
    }

    #[test]
    fn the_order_and_digest_ignore_the_files_order() {
        let one = accept(&plan(json!([
            step("a", &[]),
            step("b", &[]),
            step("c", &["a", "b"]),
            step("d", &[]),
        ])))
        .unwrap();
        let other = accept(&plan(json!([
            step("d", &[]),
            step("c", &["b", "a"]),
            step("b", &[]),
            step("a", &[]),
        ])))
        .unwrap();

        assert_eq!(one.order, other.order);
        assert_eq!(one.plan_digest, other.plan_digest);
        assert_eq!(one.order.len(), 4);
    }

    #[test]
    fn any_change_to_a_step_changes_the_digest() {
        let base = accept(&plan(json!([step("a", &[]), step("b", &["a"])]))).unwrap();
        let mut changed = plan(json!([step("a", &[]), step("b", &["a"])]));
        changed.steps[1].checks.push("extra".into());

        assert_ne!(accept(&changed).unwrap().plan_digest, base.plan_digest);
    }

    #[test]
    fn a_cycle_is_refused_naming_every_step_in_it() {
        let cyclic = plan(json!([
            step("a", &["c"]),
            step("b", &["a"]),
            step("c", &["b"]),
            step("d", &[]),
        ]));

        assert_eq!(
            refusal(&cyclic),
            [(ProblemKind::Cycle, names(&["a", "b", "c"]))]
        );
    }

    #[test]
    fn a_step_that_is_its_own_prerequisite_is_a_cycle() {
        let looped = plan(json!([step("a", &["a"]), step("b", &[])]));

        assert_eq!(refusal(&looped), [(ProblemKind::Cycle, names(&["a"]))]);
    }

    #[test]
    fn an_unknown_prerequisite_is_refused_naming_its_step() {
        let unknown = plan(json!([step("a", &[]), step("b", &["a", "missing"])]));

        assert_eq!(
            refusal(&unknown),
            [(ProblemKind::UnknownPrerequisite, names(&["b"]))]
        );
    }

    #[test]
    fn duplicates_steps_without_checks_and_bad_names_are_refused() {
        let broken = plan(json!([
            step("a", &[]),
            step("a", &[]),
            {"id": "b", "prerequisites": [], "checks": []},
            step("Bad_Name", &[]),
        ]));

        assert_eq!(
            refusal(&broken),
            [
                (ProblemKind::InvalidName, names(&["Bad_Name"])),
                (ProblemKind::InvalidName, names(&["Bad_Name"])),
                (ProblemKind::DuplicateStep, names(&["a"])),
                (ProblemKind::NoChecks, names(&["b"])),
            ]
        );
    }

    #[test]
    fn a_plan_with_no_steps_or_another_marker_is_refused() {
        let mut empty = plan(json!([]));
        assert_eq!(refusal(&empty), [(ProblemKind::NoSteps, vec![])]);
        empty.message = "plan/v2".into();
        assert_eq!(refusal(&empty), [(ProblemKind::Unreadable, vec![])]);
    }

    #[test]
    fn names_are_hyphenated_lowercase_words() {
        for good in ["a", "store-nickname", "step-2"] {
            assert!(is_name(good), "{good}");
        }
        for bad in ["", "-a", "a-", "a--b", "A", "a_b", "a b", "é"] {
            assert!(!is_name(bad), "{bad:?}");
        }
    }
}
