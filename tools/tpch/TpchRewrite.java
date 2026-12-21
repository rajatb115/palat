// SPDX-License-Identifier: MIT
// TPC-H rewrite pairs from Calcite's own rules (TPC-H pilot for experiment E9).
//
// For every query and every rule in CoreRules, apply that rule alone (HepPlanner, match
// limit) to the logical plan of the query; when it changes the plan, emit the plan before
// and after as SQL (RelToSqlConverter, PostgreSQL dialect, unquoted identifiers). Both
// sides are unparsed by Calcite, so the pair differs only by the rewrite. Keys and
// foreign keys are declared through the tables' statistics and NOT NULL through the
// column types, so rules that consult them (uniqueness, nullability) can fire.
//
// Two base plans per query: the plan as converted ("raw") and a normalized one with join
// conditions pushed into the joins and adjacent projections and filters merged
// ("normalized"), since TPC-H writes joins as comma lists with the conditions in WHERE and
// many join rules only match equi-joins. A pair records which base it came from.
//
// Usage: java -cp CALCITE_JAR:. TpchRewrite SCHEMA.json QUERY_DIR OUT.jsonl
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.google.common.collect.ImmutableList;
import org.apache.calcite.avatica.util.Casing;
import org.apache.calcite.plan.RelOptRule;
import org.apache.calcite.plan.RelOptUtil;
import org.apache.calcite.plan.hep.HepPlanner;
import org.apache.calcite.plan.hep.HepProgramBuilder;
import org.apache.calcite.rel.RelNode;
import org.apache.calcite.rel.RelReferentialConstraint;
import org.apache.calcite.rel.RelReferentialConstraintImpl;
import org.apache.calcite.rel.rel2sql.RelToSqlConverter;
import org.apache.calcite.rel.rules.CoreRules;
import org.apache.calcite.rel.type.RelDataType;
import org.apache.calcite.rel.type.RelDataTypeFactory;
import org.apache.calcite.schema.SchemaPlus;
import org.apache.calcite.schema.Statistic;
import org.apache.calcite.schema.Statistics;
import org.apache.calcite.schema.impl.AbstractTable;
import org.apache.calcite.sql.SqlDialect;
import org.apache.calcite.sql.SqlNode;
import org.apache.calcite.sql.dialect.PostgresqlSqlDialect;
import org.apache.calcite.sql.parser.SqlParser;
import org.apache.calcite.sql.type.SqlTypeName;
import org.apache.calcite.sql.validate.SqlConformanceEnum;
import org.apache.calcite.tools.FrameworkConfig;
import org.apache.calcite.tools.Frameworks;
import org.apache.calcite.tools.Planner;
import org.apache.calcite.util.ImmutableBitSet;
import org.apache.calcite.util.mapping.IntPair;

import java.io.File;
import java.io.PrintWriter;
import java.lang.reflect.Field;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

public class TpchRewrite {
  static final String SCHEMA = "TPCH";

  static class Table extends AbstractTable {
    final List<String> names = new ArrayList<>();
    final List<SqlTypeName> types = new ArrayList<>();
    List<ImmutableBitSet> keys = new ArrayList<>();
    List<RelReferentialConstraint> fks = new ArrayList<>();

    @Override public RelDataType getRowType(RelDataTypeFactory f) {
      RelDataTypeFactory.Builder b = f.builder();
      for (int i = 0; i < names.size(); i++) {
        SqlTypeName t = types.get(i);
        RelDataType ty = t == SqlTypeName.DECIMAL ? f.createSqlType(t, 15, 2)
            : t == SqlTypeName.VARCHAR ? f.createSqlType(t, 200) : f.createSqlType(t);
        b.add(names.get(i), f.createTypeWithNullability(ty, false));  // TPC-H: every column NOT NULL
      }
      return b.build();
    }

    @Override public Statistic getStatistic() {
      return Statistics.of(1000d, keys, fks, ImmutableList.of());
    }
  }

  static SqlTypeName type(String t) {
    switch (t) {
      case "INT": return SqlTypeName.INTEGER;
      case "DECIMAL": return SqlTypeName.DECIMAL;
      case "DATE": return SqlTypeName.DATE;
      default: return SqlTypeName.VARCHAR;
    }
  }

  public static void main(String[] args) throws Exception {
    ObjectMapper om = new ObjectMapper();
    JsonNode spec = om.readTree(new File(args[0]));
    Map<String, Table> tables = new LinkedHashMap<>();
    for (Iterator<String> it = spec.fieldNames(); it.hasNext(); ) {
      String name = it.next();
      Table t = new Table();
      for (JsonNode c : spec.get(name).get("columns")) {
        t.names.add(c.get("name").asText());
        t.types.add(type(c.get("type").asText()));
      }
      List<Integer> pk = new ArrayList<>();
      for (JsonNode c : spec.get(name).get("primary_key")) pk.add(t.names.indexOf(c.asText()));
      t.keys = ImmutableList.of(ImmutableBitSet.of(pk));
      tables.put(name, t);
    }
    for (Map.Entry<String, Table> e : tables.entrySet()) {
      List<RelReferentialConstraint> fks = new ArrayList<>();
      for (JsonNode fk : spec.get(e.getKey()).get("foreign_keys")) {
        Table ref = tables.get(fk.get("table").asText());
        fks.add(RelReferentialConstraintImpl.of(Arrays.asList(SCHEMA, e.getKey()),
            Arrays.asList(SCHEMA, fk.get("table").asText()),
            ImmutableList.of(IntPair.of(e.getValue().names.indexOf(fk.get("column").asText()),
                ref.names.indexOf(fk.get("ref").asText())))));
      }
      e.getValue().fks = fks;
    }
    SchemaPlus root = Frameworks.createRootSchema(false);
    SchemaPlus tpch = root.add(SCHEMA, new org.apache.calcite.schema.impl.AbstractSchema());
    for (Map.Entry<String, Table> e : tables.entrySet()) tpch.add(e.getKey(), e.getValue());
    FrameworkConfig cfg = Frameworks.newConfigBuilder()
        .parserConfig(SqlParser.config().withCaseSensitive(false).withUnquotedCasing(Casing.TO_UPPER)
            .withConformance(SqlConformanceEnum.LENIENT))
        .defaultSchema(tpch).build();
    SqlDialect dialect = new PostgresqlSqlDialect(PostgresqlSqlDialect.DEFAULT_CONTEXT.withIdentifierQuoteString(null));

    List<String> ruleNames = new ArrayList<>();
    List<RelOptRule> rules = new ArrayList<>();
    for (Field f : CoreRules.class.getFields()) {
      if (RelOptRule.class.isAssignableFrom(f.getType())) {
        ruleNames.add(f.getName());
        rules.add((RelOptRule) f.get(null));
      }
    }
    File[] files = new File(args[1]).listFiles((d, n) -> n.endsWith(".sql"));
    Arrays.sort(files);
    int fired = 0, failedParse = 0, failedUnparse = 0, emitted = 0;
    try (PrintWriter out = new PrintWriter(args[2])) {
      for (File file : files) {
        String q = file.getName().replace(".sql", "");
        String text = new String(Files.readAllBytes(file.toPath())).trim().replaceAll(";\\s*$", "");
        RelNode rel0;
        Planner planner = Frameworks.getPlanner(cfg);
        try {
          SqlNode n = planner.validate(planner.parse(text));
          rel0 = planner.rel(n).project();
        } catch (Throwable ex) {
          failedParse++;
          System.err.println(q + ": parse/convert failed: " + ex.getMessage());
          continue;
        } finally {
          planner.close();
        }
        RelNode norm;
        try {
          HepPlanner hep = new HepPlanner(new HepProgramBuilder().addMatchLimit(200)
              .addRuleCollection(ImmutableList.of(CoreRules.FILTER_INTO_JOIN, CoreRules.JOIN_CONDITION_PUSH,
                  CoreRules.FILTER_MERGE, CoreRules.PROJECT_MERGE, CoreRules.PROJECT_REMOVE)).build());
          hep.setRoot(rel0);
          norm = hep.findBestExp();
        } catch (Throwable ex) {
          norm = rel0;
        }
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (String base : new String[] {"raw", "normalized"}) {
        RelNode relB = base.equals("raw") ? rel0 : norm;
        String sql0;
        try {
          sql0 = toSql(relB, dialect);
        } catch (Throwable ex) {
          failedUnparse++;
          System.err.println(q + " (" + base + "): unparse of the base plan failed: " + ex);
          continue;
        }
        String plan0 = RelOptUtil.toString(relB);
        for (int r = 0; r < rules.size(); r++) {
          RelNode rel1;
          try {
            HepPlanner hep = new HepPlanner(new HepProgramBuilder().addMatchLimit(50)
                .addRuleInstance(rules.get(r)).build());
            hep.setRoot(relB);
            rel1 = hep.findBestExp();
          } catch (Throwable ex) {
            continue;
          }
          if (RelOptUtil.toString(rel1).equals(plan0)) continue;
          fired++;
          String sql1;
          try {
            sql1 = toSql(rel1, dialect);
          } catch (Throwable ex) {
            failedUnparse++;
            continue;
          }
          if (sql1.equals(sql0) || !seen.add(sql0 + "\u0000" + sql1)) continue;
          ObjectNode rec = om.createObjectNode();
          rec.put("query", q);
          rec.put("base", base);
          rec.put("rule", ruleNames.get(r));
          rec.putArray("pair").add(sql0).add(sql1);
          rec.put("original", text);
          out.println(om.writeValueAsString(rec));
          emitted++;
        }
        }
      }
    }
    System.err.printf("%d queries, %d rules; %d failed to parse/convert; rule fired %d times; "
        + "%d unparse failures; %d pairs emitted%n", files.length, rules.size(), failedParse, fired,
        failedUnparse, emitted);
  }

  static String toSql(RelNode rel, SqlDialect dialect) {
    RelToSqlConverter conv = new RelToSqlConverter(dialect);
    return conv.visitRoot(rel).asStatement().toSqlString(dialect).getSql().replace('\n', ' ');
  }
}
