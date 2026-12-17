# Urban Accessibility: Spatial Data Integration

**Academic team project · Python, SQL, GeoPandas, PostgreSQL/PostGIS**

## Question and workflow

Combine regional boundaries, population, income, businesses, transport stops, school catchments and points of interest to compare regional resource availability. Python handles data preparation, joins and visualisation; PostgreSQL/PostGIS stores the structured geographic data.

The index combines standardised business, stop, school-catchment and POI indicators, then maps their sum through a sigmoid. The output is a relative index, not a probability or a direct measure of travel accessibility.

## Files and setup

- `analysis.ipynb`: source notebook, with saved outputs removed and database configuration adapted for public use.
- `requirements.txt`: required packages; version compatibility has not been verified with the original data.
- `.env.example`: variable names only. Export these variables in your shell; the notebook does not automatically load an `.env` file.

Install the requirements, create a dedicated PostgreSQL database with the PostGIS extension, and run Jupyter from this folder. Supply the original inputs in this working directory: `SA2_2021_AUST_GDA2020.shp` and companion shapefile components, `Population.csv`, `Businesses.csv`, `Income.csv`, `Stops.txt`, and the `catchments_primary`, `catchments_secondary` and `catchments_future` shapefiles with their components. The POI step requests data from a NSW public ArcGIS endpoint; endpoint availability and response limits have not been retested.

The notebook contains table-recreation statements. Use an isolated database, not a shared or production database. Raw datasets and credential files are not included.

## Methodological review

- Point-in-polygon joins and catchment intersections have different counting semantics.
- POIs are requested using padded bounding boxes; exact polygon containment and API pagination need checking.
- Business observations have industry-level rows. Aggregation to one SA2 record should be reviewed before combining indicators.
- The original workflow labels geometry with SRID 4326 before an explicit reprojection later; verify the source CRS and transform before assigning SRIDs when rerunning.
- Zero and missing values should be distinguished; different weights and denominators may change rankings.
- The original report's strong income-correlation claim is not adopted here: it requires a complete paired analysis and a reported statistic.

## Attribution and reproducibility

Original DATA2001 team submission by Rosa Kwak, Refentse Bupe Ruele and Elia Kim. Team contributions are not inferred from the shared file. Public-packaging changes are limited to credential handling, output removal and review documentation. This package has not reproduced the full spatial analysis because original raw files and a configured database were not supplied.
