# PulsePlate Product Specification

Version 1.0.0 · Status: Draft · Foundation: [Project Constitution](PROJECT_CONSTITUTION.md)

## 1. Product Identity

PulsePlate is an Apple-first, planning-first nutrition and wellness platform.
Its primary value is helping people decide what to eat, prepare and buy, carry
out that plan and adapt it with continuing support. It combines nutrition and
sports physiology, food and recipe data, visual portions, behavioral coaching,
account-scoped CRM and evidence-grounded AI. These are product requirements.
Section 10 explains what evidence establishes availability.

## 2. Domain Model

Start with the person's goal and profile. Where applicable, add sport, discipline,
role, training phase, load and recovery. Use the applicable model to derive energy
requirements and nutrient targets, choose meals and portions, assemble daily and
weekly plans, then derive shopping quantities. Execution and feedback can inform
an authorized adaptation. People without a sporting specialization follow the
same journey using their ordinary activity and goals.

## 3. Profile and Sports Personalization

The person supplies physiological parameters, current goal, dietary constraints
and preferences, activity, lifestyle, budget, time and cooking context. Sporting
inputs can include discipline, playing position, competition calendar, training
phase, workload and recovery demands when relevant to the chosen model.

Discipline- and role-specific periodization is a target requirement. For each
supported use, identify the model, inputs, population and resulting change to a
target. When input is missing, follow its contract: request clarification, use a
documented default, or explain the limitation. Never infer a sensitive attribute
from an activity, meal choice or conversation.

## 4. Nutrition and Food Intelligence

Backend engines own energy, macronutrient and applicable micronutrient calculations.
Each model specifies its formula, reference values, input and output units and
conditions of use. Preserve the distinction between a measured value, a declared
value, an estimate and unavailable data.

- **FoodDB.** Identify the food, preparation and quantity basis, nutrient units,
  source and data quality. Use the food platform's provenance rules.
- **RecipeDB.** Relate ingredient quantities to preparation, finished yield,
  servings and nutrient contribution. State whether a weight is purchased,
  edible, raw or cooked when that affects the result.
- **Restaurant menus.** Attribute each menu item and serving to its source.
  Identify published values, estimates and missing fields. An unknown nutrient
  has no assumed zero value.
- **Visual portions.** Use approved food imagery, hand or other anthropometric
  references, and fixed dishware geometry with consistent scaling. Identify
  which property was validated. Converting volume to mass requires the particular
  food and its applicable density or measured calibration.

See the [food data and provenance strategy](../architecture/FOOD_DATABASE_PLATFORM_STRATEGY_v1.md).

## 5. Personalized Planning

Daily and weekly plans express targets as actionable meals and portions that
respect applicable dietary restrictions, preferences, time, budget and available
food data. Identify any constraint the generated plan cannot satisfy. Derive
shopping quantities from the selected plan, including servings and repeated
ingredients. Apply packaging rules only where the operation supports them.

A changed goal, training condition or adherence signal can motivate a proposed
revision. Show the affected targets or meals. Apply and persist a change through
the authorized backend transition once accepted. Cancellation and failure leave
the user able to identify the current plan.

## 6. FitChef and CRM

FitChef is one assistant. It explains calculations, meals and evidence, and
supports reflection, adherence and sustainable changes within wellness boundaries.
Use explicit permitted signals, acknowledge uncertainty, and use an approved
fallback when AI execution is unavailable. Present only actions supported by the
structured response and the applicable product flow.

CRM provides account-owned continuity for current goals, preferences, relevant
history and authorized support outcomes. Managed memory requires permission,
minimization, correction, deletion and a defined fallback. A removed signal must
stop influencing future personalization. Keep provider inputs limited to what
the permitted request requires. Account isolation applies across sessions.

The PRO FitChef recommendation contract returns a deterministic handoff based on
an explicit support need. The descriptor itself neither executes its destination
nor changes the plan. Existing backend contracts govern each action and its
persistence. The personalization protocol specifies desired behavior; each
implemented read, write and deletion needs separate evidence.
[FitChef contract](../contracts/FITCHEF_STRUCTURED_COACH_CONTRACT.md) ·
[Personalization protocol](../personalization/AI_ASSISTANT_PERSONALIZATION_PROTOCOL.md)

## 7. Channels and Commercial Model

The public Web channel provides free BMI calculation and results, nutrition and
wellness education, product presentation and permitted informational capabilities.
Its current contract excludes public purchase, subscription, upgrade, trial,
restore and entitlement acquisition. Apple is the primary direction for
personalized planning and subscription experiences.

FREE, PRO and VIP are canonical backend tiers. Check the exact operation and its
guard before assigning a capability to a tier. The current repository StoreKit
product table lists monthly and yearly PRO products. VIP is part of the commercial
direction; a VIP Apple offer needs separately confirmed product and release
evidence. Use StoreKit and App Store data for price, eligibility and storefront
availability. The backend verifies entitlement and controls paid access.
[Tier and channel map](../contracts/PRODUCT_TIER_MAP.md) ·
[StoreKit product contract](../contracts/IOS_STOREKIT_PRODUCTS_CONTRACT.md)

## 8. User Experience and Visual Identity

The experience should feel calm, premium and practical during repeated use.
Choose accessible controls, native Apple interaction where appropriate,
localized copy and numbers, and coherent navigation. Use canonical design
tokens, component vocabulary and approved assets. Loading, empty, disabled,
success and error states must reflect actual application state. Test a visible
action through its destination, including what the user sees when it fails.

## 9. User Journey Acceptance

The following scenarios specify expected behavior. Each applies to the channels
and operations included in the accepted release scope.

### PP-J01 — Free BMI

Given an adult reference profile, enter 180 cm and 81 kg in the free calculator.
The independent expected result is 25.0 kg/m² (81 divided by 1.80 squared),
with the applicable limitations explained. In RU, enter `81,0` and expect the
same value. Invalid height identifies the field to correct and yields no fresh
successful result.

### PP-J02 — Profile and goal

Given a saved profile, change the goal, units and a dietary constraint, save
and reopen it. The accepted values reappear together. Submit an invalid edit
and reopen again: the last accepted state remains available.

### PP-J03 — Sports context

For two predetermined profiles that differ only in training phase or workload,
select a supported model and compare the specified nutrient target (for example,
carbohydrate in g/day) with the independently approved expected values. Record
the phase/load difference, units and tolerance before the run. A person with no
sport-specific inputs can still plan; an unsupported phase or role must not
silently produce a sport-specific adjustment.

### PP-J04 — Nutrition targets

For a fixed profile within an approved formula's domain, request targets and
compare energy and each applicable nutrient with the independent reference case.
Record formula source, expected values, units, assumptions and tolerances before
executing the candidate. When an essential input is missing or outside that
domain, surface the defined limitation or validation error.

### PP-J05 — Daily and weekly planning

Given a selected period, targets and dietary constraints, request the plan and
inspect the meals, portions and aggregate values for that period. Check the
constraints against the actual ingredients. For mutually incompatible requirements,
surface the unmet constraint before the user accepts the plan.

### PP-J06 — Foods, recipes and portions

In a controlled four-serving recipe with 200 g edible ingredient contributing
20 g protein, select one serving. For even division, that serving accounts for
50 g of that ingredient and 5 g of its protein. Two such servings contribute
10 g protein from this ingredient to the plan. Record the finished recipe yield
separately. A restaurant estimate remains labeled, and an image without suitable
calibration yields no verified mass.

### PP-J07 — Shopping

Given two selected meals requiring 120 g and 80 g of the same ingredient on the
same quantity basis, generate the shopping list. It requires 200 g. Where a
packaging operation uses 150 g packs and whole-pack purchase, show two packs and
300 g to buy while retaining the required 200 g. An incompatible unit without a
valid conversion must not be silently added to those grams.

### PP-J08 — FitChef

Given a permitted request to explain a meal choice, use the authorized context,
show an understandable wellness-safe explanation and offer a supported next
action. Follow the action and check its actual destination. With the AI provider
unavailable for an AI-backed operation, observe the approved fallback. Receiving
a suggestion leaves the saved plan intact.

### PP-J09 — CRM continuity

Account A corrects its goal and clears a saved preference. On a later session,
read the corrected goal and observe the defined fallback for the cleared signal.
Use account B to check that neither A's goal nor its preference is available to B.
If the read fails, do not display a stale or foreign goal as confirmed.

### PP-J10 — Plan adaptation

Start with a saved plan and an authorized change to a goal or training condition.
Inspect the proposed differences, accept them and reopen the plan. Verify the
affected targets and meals against the expected revision. Repeat from the same
initial state and cancel: the prior plan remains current. Verify the saved version
after interruption before offering another write.

### PP-J11 — Subscription

Given an eligible Apple product and a controlled account, exercise purchase and
restore. Verify the backend access decision for a protected operation before and
after verification. Cancellation, failed verification or an ineligible account
must not grant new access. Verify the free Web journey independently, including
the absence of purchase, trial and restore actions.

### PP-J12 — Failure and recovery

Interrupt a save or disconnect a required service, then reopen and retry. The
user sees what succeeded, what remains pending or failed, and how to continue.
Verify the final saved state. Where the operation creates a record, consumes
quota or initiates a charge, check its applicable retry contract and confirm
there is no unintended duplicate effect.

## 10. Verification and Release Truth

| Claim | Evidence to record |
| --- | --- |
| Required | Accepted requirement, journey ID, constraints and applicable release scope. |
| Implemented | Exact revision, source path and reachable implementation of the named operation. Link its governing contract where applicable. A frozen contract alone records an agreed interface. |
| Enabled | Platform, tier, configuration or flag, build and required backend dependency. |
| Verified | Executed action, independent expected result, observed result and evidence for the affected layers and failure cases. |
| Released | Identified build, distribution channel, device or storefront as applicable, and confirmation of availability there. |

Use existing proofs for calculations, API contracts, integration, persistence,
authorization and actual UI actions. Record unknowns when evidence is missing.
A mock success, HTTP status, screen, coverage percentage or completed
documentation check alone cannot establish a journey result.

Two examples bound the source evidence for planning and shopping:

- The [API map](../contracts/API_CANONICAL_MAP.md) identifies the PRO backend
  weekly planner. The [shopping router](../../app/routers/shopping_list_pro.py)
  registers a separate PRO operation for generating a shopping list.
- On iOS, the [Weekly Plan Reader flag](../../ios/PulsePlate/Utilities/FeatureFlags.swift)
  evaluates to true under `DEBUG` or `WEEKLY_PLAN_READER_ENABLED` and false
  in an ordinary Release configuration without that flag. Device availability
  still requires evidence from the intended build and its distribution channel.

The accepted MVP release scope and [backlog](../roadmap/BACKLOG_LEDGER.md)
govern feature inclusion. Commercial results require observed adoption, repeat
usage, conversion, retention and economics.

## 11. Canonical References

- [Project Constitution](PROJECT_CONSTITUTION.md)
- [FREE, PRO and VIP calculation contract](FREE_PRO_CONTRACT.md)
- [Product tier and channel map](../contracts/PRODUCT_TIER_MAP.md)
- [Canonical API map](../contracts/API_CANONICAL_MAP.md)
- [FitChef structured coaching contract](../contracts/FITCHEF_STRUCTURED_COACH_CONTRACT.md)
- [Assistant personalization protocol](../personalization/AI_ASSISTANT_PERSONALIZATION_PROTOCOL.md)
- [StoreKit products](../contracts/IOS_STOREKIT_PRODUCTS_CONTRACT.md)
- [Web soft paywall contract](../contracts/soft_paywall.md)
- [Design tokens](../design/TOKENS_SOT.md) and [UI component vocabulary](../design/UI_COMPONENT_VOCABULARY.md)
- [Backlog and release scope tracking](../roadmap/BACKLOG_LEDGER.md)

This specification defines product intent and observable acceptance outcomes.
Existing contracts continue to govern routes, entitlements, changes to user
state and authorization to implement or release a capability.
