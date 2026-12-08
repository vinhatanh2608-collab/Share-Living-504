const database = db.getSiblingDB(process.env.MONGO_INITDB_DATABASE);
database.createUser({
  user: "sharedliving",
  pwd: process.env.MONGO_PASSWORD,
  roles: [{ role: "readWrite", db: database.getName() }],
});
