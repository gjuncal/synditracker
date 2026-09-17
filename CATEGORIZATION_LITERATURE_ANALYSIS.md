# Categorization refinement based on Juncal (2024) and Framil Filho (2016)

Analysis dated September 7, 2026. This document records the methodological
diagnosis that preceded the instrument revision; by itself, it does not prescribe
automatic labels.

The main contribution of these studies is that they enable SyndiTracker to describe
**how organizations connect scales, build resources, and seek to produce outcomes
over time**. The app already has a three-layer PRA structure that provides a sound
foundation. The next step is to make its units of analysis and evidence more precise.

**Sources and reading scope.** Juncal, Gabriel Souza Martins (2024), *Ação
Sindical Transnacional: Globalização Contra-Hegemônica no Setor de Serviços*,
especially its methodology, sector comparison, logistics case, and PRA analysis,
pp. 23–27, 76–79, 118–126, and 152–167. Framil Filho, Ricardo (2016), *O
internacionalismo operário entre o local e o global: As redes sindicais de
trabalhadores químicos e metalúrgicos no Brasil*, especially its methodology,
network operation, social dialogue, limitations, and conclusions, pp. 45–50,
103–115, 123–124, 147–148, 163–176, and 186–198. Figures 3, 4, and 5 in Juncal
and figure 3 in Framil were visually checked. The references below use the actual
page numbers; some references in Juncal's table of contents and list of figures are
offset.

Both works are qualitative studies based on interviews, documents, and field
research. Their accounts are situated historical evidence. The fields and rules
suggested below are a proposed operationalization for the app, not a ready-made
taxonomy prescribed by the authors.

**Implementation status on September 17, 2026.** The conservative 0.1.1 package
implemented the evidence and consistency corrections that did not depend on the
first human-reviewed batch: one shared codebook for both classifiers, examples and
boundary rules, institutional actor types, explicit B/C states, sources in layer C,
and persisted rationales. The layer A enumeration was preserved. New categories,
qualifiers, GFA stages, outcomes, and resource–organization relationships remain
deliberately deferred until the pilot is complete. Full traceability is available in
the [0.1.1 release report](RELEASE_0.1.1.md).

## 1. What each study contributes

**Juncal: different resources, at different scales, with different trajectories.**
The comparison among banking, retail, and logistics shows that international
intervention may rely on existing national resources or help build them. Organizing
workers, creating a network, mobilizing a campaign, and using a global framework
agreement (GFA) occupy different positions in those trajectories. At Jadlog, a
pre-existing international agreement coexists with difficulties in unionization and
workplace implementation; training and organizing therefore become central
(pp. 119–123, 157–167).

**Framil: network operation depends on alignment with local interests and on
negotiations that also impose limits.** Brazilian networks have a dual role: they
connect unions within the country and establish international links. A formally
national network may use foreign contacts to pressure corporate headquarters and
produce local effects. Its operation involves knowledge production, training,
solidarity, dialogue, and conflict. Internationalization may coexist with
representation restricted to direct employees and with difficulty engaging other
movements (pp. 108–115, 163–176, 186–198).

Together, the studies support a more precise research question: **who mobilizes
which resource, through which mechanism, at which scale, for which workers, and with
which documented effects?**

## 2. What the app already provides

The [current codebook](config/sindical/codebook.yaml) has 14 repertoire categories
in layer A; four resources in layer B, with the modes `mobiliza`, `constroi`, and
`converte`, multiple attributions, and optional subdimensions; and articulation,
intermediation, framing, and learning/flexibility in layer C, linked to the campaign.
Events and documents are separate units. Provenance, instrument versions, and human
review are also represented.

These elements already accommodate an important part of the literature. The main
gaps are:

| Aspect | Current state | Proposed refinement |
|---|---|---|
| Action | One primary category mixes action forms, actor arrangements, and solidarity | Separate the action form from its qualifiers and recognize organizing work |
| Resource | Assigned to the event, without a specific organization for each attribution | Relate organization, resource, mode, scale, and evidence |
| Coordination | Layer C evaluates campaign capacities with insufficient document context | Require passages that demonstrate the mechanism and allow “not assessable” |
| Network | Creation and meetings are repertoires; organizations may represent networks generically | Preserve network identity across different events and campaigns |
| Transnationality | Proposed from target, countries of occurrence, and time window | Distinguish occurrence geography, international ties, and ratified coordination |
| Agreements | GFA combines negotiation, signature, and renewal | Distinguish stages, use, coverage, and effects |
| Outcomes and limits | Appear incidentally in text | Record effects and obstacles with a source and date when reported |

## 3. Changes to categorization content

### Recognize organizing work

Four additions to layer A deserve a pilot:

| Candidate category | Positive criterion | Attribution boundary |
|---|---|---|
| Grassroots organizing / unionization | Concrete outreach, collective recruitment, workplace organization deployment, or strengthening | A general statement of intent does not demonstrate execution or increased membership |
| Union training | A course or training activity delivered to develop union work | Attendance at an international meeting alone does not demonstrate training or learning |
| Research and information exchange | Organized production or sharing of information about working conditions, sites, or the company to support action | Routine administrative communication is insufficient; internal exchange is not automatically public denunciation |
| Negotiation / social-dialogue round | An actual meeting with employer representatives about identifiable demands | A union-only meeting is not negotiation with the company; “social dialogue” may also name a general paradigm |

The first two are particularly relevant to the Jadlog case (Juncal, pp. 119–123).
Research and exchange have a distinct role in reducing information asymmetry in
Framil (pp. 112–115). The distinction between an internal meeting and negotiation is
clear in the analysis of social dialogue (Framil, pp. 147–148).

The current instrument has another visible gap: screening recognizes protests and
demonstrations, but the codebook has no dedicated category. Separating them from
denunciation should be validated in the same pilot.

**The action form and participant composition should be distinguishable.** A protest
may involve unions and NGOs and express solidarity with workers in another country.
“Protest,” “coalition with an NGO,” and “cross-border solidarity” answer different
questions. An initial solution may preserve one primary action while recording
composition and solidarity as evidence-backed qualifiers. Old codes must retain
their version and have explicit correspondence rules.

When an article reports distinct actions at identifiable times or places, separate
events should be considered. When it describes dimensions of the same action,
qualifiers avoid inflating the count. The problem of assigning an event a coalition
that is demonstrated only at campaign level is documented in the
[phase-0 gold standard notes](gold/README.md).

### Distinguish geography, scale, and international mechanism

Framil describes national networks that activate international contacts in a
targeted and informal way. “Boomerang politics” connects a local problem, external
support, pressure on company leadership, and a possible local return
(pp. 109–112).

To capture this, a record should distinguish:

- **Where the action occurred:** countries and locations of the activity.
- **Who coordinated:** organizations and relationships explicitly documented.
- **Which level was activated:** local, national, regional, or global headquarters;
  an institutional body, when relevant.
- **How the connection operated:** information exchange, material or training
  support, headquarters pressure, joint campaigning, coordinated stoppages, or use
  of an international instrument.

An action physically concentrated in Brazil may contain a demonstrated transnational
relationship. Two strikes against the same company in different countries may also
be independent. The company's nationality, the presence of a global union
federation's name, or the number of countries does not settle this distinction.

The app's current grouping rule—same target, at least two countries, and a ten-day
window—may continue to discover candidates. Recognizing other forms of connection
requires an explicit revision of the transnationality protocol while preserving
evidence and human ratification. This recommendation revises a methodological
decision recorded in the project and must not be applied silently through a prompt
change alone.

### Track networks and agreements over time

A network may exist for years, support several campaigns, and pass through periods
of different activity levels. Its foundation, meetings, training, and negotiations
are events in its trajectory. Campaigns may also contain rounds separated by months
or years; a ten-day window identifies temporal clusters but does not establish all
of that continuity.

The minimum step is to use `organizacao` to identify the network correctly and
record its participation in events. Relationships between organizations may be
added when documents support composition and support claims. The existence of
contacts must not be confused with formal affiliation. A lack of recent news does
not demonstrate inactivity.

For GFAs, the instrument should distinguish **demand/negotiation, signature, renewal,
dissemination/training, monitoring, invocation after a breach, and response
obtained**. This may begin as a qualifier on the agreement record, without turning
every stage into a primary category.

The agreement text, the groups it intends to cover, and its observed implementation
must be separated. Juncal identifies different agendas in banking GFAs
(pp. 76–77). Framil shows supplier clauses whose wording limits their reach, as well
as union use of these instruments in concrete conflicts (pp. 167–169). Signature
does not demonstrate compliance or effective coverage of the entire supply chain.

### Make layer B relational

The minimum desired record is **organization + resource + mode + scale + evidence**.
When conversion is demonstrated, the rationale should state the source-to-target
relationship; those fields should become structured only if the pilot shows a
recurring need.

Juncal distinguishes the coordinating role of global union federations from the
direct exercise of structural power by unions close to production
(pp. 155–156). This prevents the same resource from being assigned indiscriminately
to every participant in an event.

The instrument must also distinguish:

- **Availability:** the source reports that an agreement, fund, organization, or
  productive position is available in that context.
- **Use/building/conversion:** the event documents the mobilization or transformation
  of a resource.
- **Effect:** the source reports what changed, when, and for whom.

Availability is context, not another layer B action mode. Holding a strike does not
demonstrate its effectiveness, and the existence of coordination does not demonstrate
victory. Framil reports that shifting production can neutralize pressure; Kassel
workers' refusal to assemble axles transferred from São Bernardo is evidence of a
specific productive-solidarity mechanism (p. 123).

### Record representation, obstacles, and outcomes

These dimensions initially belong in an optional review form:

| Dimension | Example content |
|---|---|
| Issue | Pay, freedom of association, working conditions, health, equality, employment, public services |
| Workers covered | Direct employees, outsourced workers, suppliers, franchises, self-employed/platform workers, when described |
| Obstacle | Cost, translation, union fragmentation, conflicting priorities, restricted workplace access, employer opposition, production diversion |
| Outcome | Organization created/strengthened, negotiation space opened, commitment made, reported material change, verified implementation, deadlock, or retreat |

Representation, intended benefit, and observed benefit are different relationships.
Framil shows that geographic expansion does not guarantee the inclusion of outsourced
workers or engagement with social movements (pp. 163–170, 192–194). In Juncal,
federation and UNI accounts differ on priorities and the intensity of campaign
support (pp. 124–126). The review form should preserve these differences and identify
which organization reports each assessment.

## 4. Three application examples

| Case in the studies | Reading the record should preserve | Inference to avoid |
|---|---|---|
| Jadlog / FINDECT / UNI (Juncal, pp. 119–123) | Organizing and training in Brazil supported through international links; a pre-existing GFA; representation and continuity difficulties | Classifying the entire process as GFA signature or presenting unionization as complete |
| National network at ThyssenKrupp (Framil, pp. 109–111) | A formally national organization with international contacts and support, including in the headquarters country | Requiring a formal global network to recognize the connection or treating every contact as coordinated action |
| Mercedes: São Bernardo and Kassel (Framil, p. 123) | Strike, employer attempt to shift production, and solidarity refusal at the other plant; relationship between organization and productive pressure | Inferring coordination only from coincident strikes or asserting a final outcome not documented in the passage |

These examples support reading rules. They must not automatically become dated events
based on the interview or dissertation publication date.

## 5. Concrete corrections required in the instrument

**Layer C needs sources.** Before 0.1.1,
[`repo.py`](src/synditracker/db/repo.py) prepared only action types, countries, and
dates. The classifier also received a heuristic coordination sentence, which was
insufficient to recognize negotiated disagreements or strategic change.
[`stages.py`](src/synditracker/jobs/stages.py) retained only positive capacities and
did not persist their rationales. Version 0.1.1 added identified document passages
and now preserves the assessment, rationale, and source.

**Absence of evidence needs its own representation.** Version 0.1.1 replaced layer
C's `presente: bool` and layer B's requirement for at least one resource with explicit
states in [`pra_schemas.py`](src/synditracker/coding/pra_schemas.py). “Present,”
“absent with evidence,” “not assessable,” and “contradictory evidence” prevent silence
from becoming absence or a forced attribution. Layers B and C still require human
validation.

**The geographic metric needs a precise name.**
[`metrics.py`](src/synditracker/review/painel/metrics.py) should present events with at
least two countries as multi-country occurrences and distinguish this from
participation in a ratified transnational campaign.

**Actor type must survive extraction.** Version 0.1.1 carries `organizacao.tipo`
through extraction and resolution in
[`entities.py`](src/synditracker/resolve/entities.py). Distinguishing a union,
federation, network, and support organization matters for the mechanisms described in
the studies.

**The codebook must govern both extraction paths.** Version 0.1.1 removed the
duplicated enumeration from [`llm/schemas.py`](src/synditracker/llm/schemas.py) and
now builds the schema and [extraction prompt](config/sindical/prompts/tier2_extracao.jinja)
from the same YAML used by the [Sorter](src/synditracker/sort/classifier.py), including
positive and negative examples and boundary rules.

## 6. Cautions when translating qualitative research into classification

“Counter-hegemonic,” “new internationalism,” and “successful network” are
interpretations discussed by the authors. The app can support their investigation
with indicators and cases; turning them into automatic labels for news articles would
require a separate protocol.

Juncal's comparative figures (pp. 165–166) help formulate questions about resources
before and after international intervention. They are qualitative syntheses, not a
calibrated scale for automatically assigning high or low power to an entire sector.
There is also a tension between the statement on p. 165 about no previous
international power and the figure itself, which depicts international institutional
power in retail and logistics; the pre-existing GFA is also described in the text.
Records must follow the evidence for each case.

The theoretical correspondence should also be explicit. Some passages in Juncal
discuss “international structural power” in connection with pressure through a
network and headquarters (pp. 159–162). Under the current codebook, a structural
attribution requires a link to the position in production or the labor market. The
operational rule should record the demonstrated mechanism and leave the broader
interpretation to review instead of silently replacing the definition.

The studies do not support estimates of the global frequency of these mechanisms.
Interview accounts may offer evidence that a short news article does not contain. To
evaluate the news classifier, reviewers must check what the news sources actually
report; knowledge from the dissertations cannot silently fill gaps in the classified
document.

## 7. Recommended execution order

1. **Write and pilot the rules.** Prepare a small manually coded set that contrasts
   organizing, negotiation, solidarity, coordination, and agreement implementation.
   An initial batch of 20–30 cases can refine definitions; it is not global
   statistical validation. Include industrial, banking, retail, and logistics cases,
   ambiguous cases, and insufficient evidence.
2. **Correct evidence and naming.** Give layer C sources, allow abstention in B/C,
   preserve rationales, and distinguish geography from ratified transnationality in
   the dashboard. These steps make the existing analysis more defensible.
3. **Publish a revised instrument version.** Validate additions to the repertoire,
   qualifiers, GFA stages, and resource attribution by organization and scale.
   Propagate the revision to both classification paths and the interface, while
   preserving historical records with their original version.
4. **Consolidate relationships and trajectories from the pilot.** Link networks,
   campaigns, events, and outcomes when recurring evidence justifies those fields.
   Continuity must be supported by sources, not created solely by widening a time
   window.

Evaluation should measure recall for organizing actions, category confusion, false
coordination attribution, and treatment of “not reported.” Use double coding when two
researchers are available and measure agreement by dimension. Keep campaigns and
networks separated between development and evaluation sets so documents from the
same case do not indirectly reveal answers. The project's evaluation infrastructure
can be reused.

The expected gain is the ability to compare which forms of international support
strengthen local organization, when a GFA is actually used, which workers are
reached, and which obstacles explain different trajectories. Both studies directly
support these questions, while repertoire counts alone answer them only weakly.
