DO $$
BEGIN
  EXECUTE format(
    'ALTER ROLE %I IN DATABASE %I SET search_path = public',
    current_user,
    current_database()
  );
END
$$;
